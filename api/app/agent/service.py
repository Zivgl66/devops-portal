"""The agent container (`python -m app.agent`): everything that talks to the ops systems.

It shares nothing with the api but Postgres:
- diagnosis runs: claims queued `agent_runs` (SKIP LOCKED), runs the tool loop, writes
  `agent_steps` (pg_notify carries them live to the api);
- changes: makes approved `agent_actions` and their undos (see actions.py);
- "Test connection" for agent connectors: answers the `connector_tests` rows the api requested.

Only this container holds the agent connectors' secrets (Kubernetes token, Jenkins, Bitbucket...).
Several replicas are safe: every queue is claimed with SKIP LOCKED.
"""

import asyncio
import contextlib
import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent import actions
from app.agent.runner import agent_enabled, claim_next, reap_stale, run_agent
from app.config import Settings, get_settings
from app.connectors import store
from app.connectors.runtime import Runtime
from app.connectors.types import REGISTRY
from app.db import make_engine, make_sessionmaker
from app.models import ConnectorTest

log = logging.getLogger("devops_portal.agent")

HEARTBEAT = Path("/tmp/agent-heartbeat")  # the liveness probe checks its age
CHECK_TIMEOUT = 20


class AgentPool:
    """Runs queued agent runs as background tasks, at most `settings.agent_concurrency` at once,
    so a long run never holds up approvals or connection tests."""

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], settings: Settings, runtime: Runtime
    ) -> None:
        self.sessions, self.settings, self.runtime = sessions, settings, runtime
        self.tasks: set[asyncio.Task[str]] = set()

    async def fill(self) -> int:
        started = 0
        while len(self.tasks) < self.settings.agent_concurrency:
            async with self.sessions() as session:
                if not await agent_enabled(session):
                    break
                run_id = await claim_next(session)
                if run_id is None:
                    break
                assistant = await self.runtime.get_assistant(session)
            task = asyncio.create_task(run_agent(self.sessions, self.settings, assistant, run_id))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
            log.info("agent run %s started", run_id)
            started += 1
        return started

    async def reap(self) -> int:
        async with self.sessions() as session:
            runs = await reap_stale(session, self.settings.agent_max_seconds + 600)
            changes = await actions.reap(session, 900)
        return runs + changes

    async def drain(self) -> None:
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)


async def work_actions(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    transports: dict[str, Any] | None = None,
    limit: int = 10,
) -> int:
    """Make approved changes and undos, one at a time."""
    done = 0
    while done < limit:
        async with sessions() as session:
            action = await actions.claim(session)
            if action is None:
                break
            log.info("change %s (%s) %s", action.id, action.tool, action.status)
            await actions.perform(session, settings, action, transports)
        done += 1
    return done


async def run_checks(session: AsyncSession, settings: Settings, limit: int = 5) -> int:
    """Answer the connection tests the api queued for agent connectors."""
    rows = (
        await session.scalars(
            select(ConnectorTest)
            .where(
                ConnectorTest.requested_at.is_not(None),
                or_(
                    ConnectorTest.tested_at.is_(None),
                    ConnectorTest.tested_at < ConnectorTest.requested_at,
                ),
            )
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    ).all()
    if not rows:
        return 0
    connectors = {c.name: c for c in await store.load_all(session, settings)}
    for row in rows:
        found = connectors.get(row.name)
        if found is None:
            ok, message = False, "connector not found"
        elif found.error is not None:
            ok, message = False, found.error
        else:
            try:
                outcome = await asyncio.wait_for(
                    REGISTRY[found.type].test(settings, found.config, found.secrets),
                    CHECK_TIMEOUT,
                )
                ok, message = outcome.ok, outcome.message
            except TimeoutError:
                ok, message = False, f"no answer within {CHECK_TIMEOUT}s"
            except Exception as exc:  # a broken check must not stop the agent
                log.exception("connection test for %s failed", row.name)
                ok, message = False, f"the check failed: {exc}"
        row.ok, row.message, row.tested_at = ok, message[:2000], datetime.now(UTC)
    await session.commit()
    return len(rows)


async def agent_loop(
    pool: AgentPool,
    stop: asyncio.Event,
    transports: dict[str, Any] | None = None,
) -> None:
    sessions, settings = pool.sessions, pool.settings
    passes = 0
    while not stop.is_set():
        try:
            if passes % 150 == 0:
                await pool.reap()
            await pool.fill()
            await work_actions(sessions, settings, transports)
            async with sessions() as session:
                await run_checks(session, settings)
            await asyncio.to_thread(HEARTBEAT.touch)
        except Exception:
            log.exception("agent queue check failed")
        passes += 1
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), settings.agent_poll_seconds)


def alive(max_age: float = 120) -> bool:
    """For the liveness probe: did the loop finish a pass recently?"""
    try:
        return time.time() - HEARTBEAT.stat().st_mtime < max_age
    except OSError:
        return False


async def main() -> None:
    from app.worker import stop_on_signals

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    settings = get_settings()
    engine = make_engine(settings)
    sessions = make_sessionmaker(engine)
    runtime = Runtime(settings)  # the LLM client from the connectors, rebuilt on change
    stop = asyncio.Event()
    stop_on_signals(stop)
    pool = AgentPool(sessions, settings, runtime)
    log.info("agent started (%s runs at once, polling every %ss)", settings.agent_concurrency,
             settings.agent_poll_seconds)  # fmt: skip
    try:
        await agent_loop(pool, stop)
    finally:
        await pool.drain()
        await runtime.aclose()
        await engine.dispose()
        log.info("agent stopped")
