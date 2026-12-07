"""Background jobs: send queued email, watch SLA clocks, sync Jira, auto-close resolved tickets,
draft and embed knowledge-base summaries, and run the diagnosis agent.

Run with `python -m app.worker`. Several workers can run at once: email rows are claimed with
FOR UPDATE SKIP LOCKED, and the other jobs take a Postgres advisory lock so only one worker runs
each pass.
"""

import asyncio
import contextlib
import logging
import signal
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.runner import agent_enabled, claim_next, reap_stale, run_agent
from app.config import Settings, get_settings
from app.connectors.runtime import Runtime
from app.db import make_engine, make_sessionmaker
from app.llm.client import EmbeddingError
from app.models import EmailOutbox, KbEntry, Ticket
from app.services import jira_tickets, sla
from app.services.assistant import Assistant, AssistantError
from app.services.emails import Mailer, make_mailer
from app.services.jira import JiraClient, JiraError, make_jira
from app.services.notify import admins, key_of, notify, team_members
from app.services.tickets import OPEN_STATUSES, record

log = logging.getLogger("devops_portal.worker")

MAX_ATTEMPTS = 6
LOCK_SLA = 0x5_1A
LOCK_JIRA = 0x7_12A
LOCK_CLOSE = 0xC_105E
KB_BATCH = 5
EMBED_BATCH = 50


async def _try_lock(session: AsyncSession, key: int) -> bool:
    """A transaction-scoped advisory lock: released on commit/rollback."""
    return bool(await session.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": key}))


# --- email -------------------------------------------------------------------------------------


async def deliver_emails(
    session: AsyncSession, mailer: Mailer, now: datetime, batch: int = 50
) -> int:
    rows = (
        await session.scalars(
            select(EmailOutbox)
            .where(
                EmailOutbox.sent_at.is_(None),
                EmailOutbox.attempts < MAX_ATTEMPTS,
                EmailOutbox.next_attempt_at <= now,
            )
            .order_by(EmailOutbox.id)
            .limit(batch)
            .with_for_update(skip_locked=True)
        )
    ).all()
    sent = 0
    for email in rows:
        try:
            await mailer.send(email.to_address, email.subject, email.text_body, email.html_body)
        except Exception as exc:  # any failure: back off and retry later
            email.attempts += 1
            email.last_error = f"{type(exc).__name__}: {exc}"[:2000]
            email.next_attempt_at = now + timedelta(minutes=2**email.attempts)
            log.warning("email %s to %s failed (attempt %s): %s", email.id, email.to_address,
                        email.attempts, exc)  # fmt: skip
        else:
            email.sent_at = now
            email.attempts += 1
            sent += 1
    await session.commit()
    return sent


# --- SLA ---------------------------------------------------------------------------------------


async def check_sla(session: AsyncSession, settings: Settings, now: datetime) -> int:
    """Warn at 75% of each clock and alert on breach, once per deadline."""
    if not await _try_lock(session, LOCK_SLA):
        return 0
    tickets = (
        (
            await session.scalars(
                select(Ticket).where(
                    Ticket.status.in_(OPEN_STATUSES),
                    Ticket.sla_paused_at.is_(None),
                    (Ticket.response_breached_at.is_(None) & Ticket.first_response_at.is_(None))
                    | (Ticket.resolution_breached_at.is_(None) & Ticket.resolved_at.is_(None)),
                )
            )
        )
        .unique()
        .all()
    )
    alerts = 0
    team = None
    for ticket in tickets:
        for which in ("response", "resolution"):
            c = sla.clock(ticket, which, now)  # type: ignore[arg-type]
            if c is None or c.state not in ("warning", "breached"):
                continue
            warned = f"{which}_warned_at"
            breached = f"{which}_breached_at"
            key = key_of(settings, ticket)
            target = "a first response" if which == "response" else "a resolution"
            if c.state == "breached" and getattr(ticket, breached) is None:
                setattr(ticket, breached, now)
                setattr(ticket, warned, getattr(ticket, warned) or now)
                if team is None:
                    team = await team_members(session)
                people = [ticket.assignee] if ticket.assignee else team
                record(
                    session,
                    ticket,
                    None,
                    "sla_breached",
                    {"clock": which},
                    internal=True,
                    touch=False,
                )
                await notify(
                    session, settings, [*people, *(await admins(session))], ticket=ticket,
                    kind="sla_breach",
                    title=f"SLA breached: {key} missed its {which} target",
                    body=f"{ticket.title}\n\nPriority {ticket.priority}. {target.capitalize()} "
                    f"was due {c.due_at:%Y-%m-%d %H:%M} UTC.",
                )  # fmt: skip
                alerts += 1
            elif c.state == "warning" and getattr(ticket, warned) is None:
                setattr(ticket, warned, now)
                if team is None:
                    team = await team_members(session)
                await notify(
                    session, settings, [ticket.assignee] if ticket.assignee else team,
                    ticket=ticket, kind="sla_warning",
                    title=f"SLA warning: {key} needs {target} by {c.due_at:%H:%M} UTC",
                    body=f"{ticket.title}\n\nPriority {ticket.priority}. 75% of the time is used.",
                )  # fmt: skip
                alerts += 1
    await session.commit()
    return alerts


# --- Jira --------------------------------------------------------------------------------------


async def sync_jira(
    session: AsyncSession, settings: Settings, client: JiraClient, now: datetime, batch: int = 50
) -> int:
    if not await _try_lock(session, LOCK_JIRA):
        return 0
    due = now - timedelta(minutes=settings.jira_sync_minutes)
    recent = now - timedelta(days=7)
    tickets = (
        (
            await session.scalars(
                select(Ticket)
                .where(
                    Ticket.jira_key.is_not(None),
                    Ticket.status.in_(OPEN_STATUSES) | (Ticket.updated_at >= recent),
                    Ticket.jira_synced_at.is_(None) | (Ticket.jira_synced_at <= due),
                )
                .order_by(Ticket.jira_synced_at.nulls_first())
                .limit(batch)
            )
        )
        .unique()
        .all()
    )
    changed = 0
    for ticket in tickets:
        try:
            if await jira_tickets.refresh(session, ticket, client):
                changed += 1
        except JiraError as exc:
            log.warning("Jira sync of %s failed: %s", ticket.jira_key, exc)
            ticket.jira_synced_at = now  # try again next period, not every pass
    await session.commit()
    return changed


# --- auto-close ---------------------------------------------------------------------------------


async def auto_close(session: AsyncSession, settings: Settings, now: datetime) -> int:
    if settings.auto_close_days <= 0 or not await _try_lock(session, LOCK_CLOSE):
        return 0
    cutoff = now - timedelta(days=settings.auto_close_days)
    tickets = (
        (
            await session.scalars(
                select(Ticket).where(Ticket.status == "resolved", Ticket.resolved_at <= cutoff)
            )
        )
        .unique()
        .all()
    )
    for ticket in tickets:
        ticket.status = "closed"
        ticket.closed_at = now
        record(session, ticket, None, "status_changed",
               {"from": "resolved", "to": "closed", "auto": "no reply"})  # fmt: skip
        await notify(
            session, settings, [ticket.requester], ticket=ticket, kind="status",
            title=f"{key_of(settings, ticket)} was closed",
            body=f"{ticket.title}\n\nIt was resolved {settings.auto_close_days} days ago and "
            "nobody reopened it. Reply on the ticket if you still need help.",
        )  # fmt: skip
    await session.commit()
    return len(tickets)


# --- knowledge base ----------------------------------------------------------------------------


async def draft_kb(session: AsyncSession, settings: Settings, assistant: Assistant) -> int:
    """Draft a summary for each newly resolved ticket and ask its assignee to review it."""
    if not assistant.available:
        return 0
    entries = (
        (
            await session.scalars(
                select(KbEntry)
                .where(KbEntry.status == "pending")
                .order_by(KbEntry.created_at)
                .limit(KB_BATCH)
                .with_for_update(skip_locked=True, of=KbEntry)
            )
        )
        .unique()
        .all()
    )
    done = 0
    for entry in entries:
        try:
            await assistant.draft_entry(session, entry)
        except AssistantError as exc:
            entry.attempts += 1
            entry.last_error = exc.message
            if entry.attempts >= MAX_ATTEMPTS:
                entry.status = "failed"
            continue
        done += 1
        ticket = entry.ticket
        if ticket is None:
            continue
        await notify(
            session, settings, [ticket.assignee], ticket=ticket, kind="kb_draft",
            title=f"Review the knowledge-base summary for {key_of(settings, ticket)}",
            body=f"{entry.title}\n\nApprove it on the ticket so the assistant can suggest the fix "
            "to people with the same problem.",
        )  # fmt: skip
    await session.commit()
    return done


async def embed_kb(session: AsyncSession, assistant: Assistant) -> int:
    """Embed approved entries that have no vector yet, or one from another embedding model."""
    if assistant.embedder is None:
        return 0
    entries = (
        (
            await session.scalars(
                select(KbEntry)
                .where(assistant.needs_embedding())
                .limit(EMBED_BATCH)
                .with_for_update(skip_locked=True, of=KbEntry)
            )
        )
        .unique()
        .all()
    )
    try:
        done = await assistant.embed_entries(session, list(entries))
    except EmbeddingError:
        await session.rollback()
        raise
    await session.commit()
    return done


# --- diagnosis agent ------------------------------------------------------------------------------


class AgentPool:
    """Runs queued agent runs as background tasks, at most `settings.agent_concurrency` at once,
    so a long run never holds up email or SLA checks."""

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
            return await reap_stale(session, self.settings.agent_max_seconds + 600)

    async def drain(self) -> None:
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)


async def agent_loop(pool: AgentPool, stop: asyncio.Event) -> None:
    passes = 0
    while not stop.is_set():
        try:
            if passes % 150 == 0:
                await pool.reap()
            await pool.fill()
        except Exception:
            log.exception("agent queue check failed")
        passes += 1
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), pool.settings.agent_poll_seconds)


# --- loop --------------------------------------------------------------------------------------


async def run_once(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    mailer: Mailer,
    jira: JiraClient | None,
    runtime: Runtime | None = None,
) -> None:
    now = datetime.now(UTC)
    assistant: Assistant | None = None
    if runtime is not None:
        async with sessions() as session:
            assistant = await runtime.get_assistant(session)
    jobs = [
        ("email", lambda s: deliver_emails(s, mailer, now)),
        ("sla", lambda s: check_sla(s, settings, now)),
        ("auto-close", lambda s: auto_close(s, settings, now)),
    ]
    if assistant is not None:
        jobs.append(("kb-draft", lambda s: draft_kb(s, settings, assistant)))
        jobs.append(("kb-embed", lambda s: embed_kb(s, assistant)))
    if jira is not None:
        jobs.append(("jira", lambda s: sync_jira(s, settings, jira, now)))
    for name, job in jobs:
        async with sessions() as session:
            try:
                done = await job(session)
                if done:
                    log.info("%s: %s", name, done)
            except Exception:
                await session.rollback()
                log.exception("worker job %s failed", name)


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    settings = get_settings()
    engine = make_engine(settings, direct=True)  # advisory locks: no RDS Proxy
    sessions = make_sessionmaker(engine)
    mailer = make_mailer(settings)
    jira = make_jira(settings)
    runtime = Runtime(settings)  # LLM clients from the connectors, rebuilt on change
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # Windows
            loop.add_signal_handler(sig, stop.set)
    pool = AgentPool(sessions, settings, runtime)
    agents = asyncio.create_task(agent_loop(pool, stop))
    log.info("worker started (email=%s, jira=%s, every %ss)", settings.email_backend,
             "on" if jira else "off", settings.worker_interval_seconds)  # fmt: skip
    while not stop.is_set():
        await run_once(sessions, settings, mailer, jira, runtime)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), settings.worker_interval_seconds)
    await agents
    await pool.drain()
    if jira is not None:
        await jira.aclose()
    await runtime.aclose()
    await engine.dispose()
    log.info("worker stopped")


async def pending_emails(session: AsyncSession) -> int:
    return (
        await session.scalar(
            select(func.count()).select_from(EmailOutbox).where(EmailOutbox.sent_at.is_(None))
        )
        or 0
    )


if __name__ == "__main__":
    asyncio.run(main())
