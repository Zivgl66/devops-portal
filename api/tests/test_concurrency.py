"""Two people act on the same thing at the same moment.

These tests need several connections and real commits, so they use the `live` app instead of the
usual rolled-back transaction. "Someone else" is a transaction that changed the row but hasn't
committed yet: the request must wait for it, then judge by what it left behind.
"""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import exists, insert, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import AgentAction, AgentRun, Ticket, Watcher
from app.models.base import Base
from app.worker import auto_close
from tests.conftest import AGENT_KEY, Actors, make_settings
from tests.test_actions import bitbucket
from tests.test_adapters import add_connector
from tests.test_tickets import PROBLEM, category_id, move, open_ticket


@pytest.fixture
async def sessions(engine):
    """Sessions that really commit. What the test wrote is deleted afterwards: every table that
    was empty before (all but the ones the migrations seed) is emptied again."""
    async with engine.connect() as conn:
        empty = [
            table
            for table in reversed(Base.metadata.sorted_tables)
            if not await conn.scalar(select(exists().select_from(table)))
        ]
    yield async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        for table in empty:
            await conn.execute(table.delete())


@pytest.fixture
async def live(sessions, app_factory):
    app = app_factory(connectors_encryption_key=AGENT_KEY)
    app.state.sessionmaker = sessions
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield await Actors(client).ready("admin", "contributor", "user")


async def after_someone_else(engine, request, *changes):
    """Make `changes` without committing, start `request`, let it run into them, commit.
    Returns the request's response."""
    async with engine.connect() as other:
        for change in changes:
            await other.execute(change)
        pending = asyncio.create_task(request)
        async with asyncio.timeout(10), engine.connect() as watch:
            blocked = text(
                "SELECT count(*) FROM pg_stat_activity"
                " WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )
            while not await watch.scalar(blocked):
                assert not pending.done(), "the request didn't wait for the other change"
                await watch.rollback()  # a new snapshot of pg_stat_activity
                await asyncio.sleep(0.02)
        await other.commit()
    async with asyncio.timeout(10):
        return await pending


def lock(ticket: dict):
    """What every request that changes a ticket does first."""
    return select(Ticket.id).where(Ticket.id == ticket["id"]).with_for_update(key_share=True)


async def ticket_row(sessions, ticket: dict) -> Ticket:
    async with sessions() as session:
        return await session.get(Ticket, ticket["id"])


async def test_the_second_status_change_sees_the_first(live, sessions, engine):
    """Resolving and rejecting at once were both accepted: a rejected ticket with a resolution."""
    t = await open_ticket(live)
    resolve = (
        update(Ticket)
        .where(Ticket.id == t["id"])
        .values(status="resolved", resolved_at=datetime.now(UTC), root_cause="quota")
    )
    reject = move(live, "admin", t["key"], "rejected", comment="not ours")
    resp = await after_someone_else(engine, reject, resolve)
    assert resp.status_code == 409 and "resolved can't move to rejected" in resp.text
    row = await ticket_row(sessions, t)
    assert row.status == "resolved" and row.root_cause == "quota"


async def test_a_comment_sees_the_new_status_and_assignee(live, sessions, engine):
    """The requester answers just as the ticket is assigned and starts waiting for them: the
    ticket goes back to the assignee."""
    t = await open_ticket(live)
    ask = (
        update(Ticket)
        .where(Ticket.id == t["id"])
        .values(
            status="waiting_on_user",
            sla_paused_at=datetime.now(UTC),
            assignee_id=live.ids["contributor"],
        )
    )
    reply = live.call("user", "POST", f"/api/tickets/{t['key']}/comments", json={"body": "prod"})
    resp = await after_someone_else(engine, reply, ask)
    assert resp.status_code == 201
    assert resp.json()["status"] == "in_progress"
    assert resp.json()["assignee"]["id"] == live.ids["contributor"]
    box = (await live.call("contributor", "GET", "/api/notifications")).json()
    assert box["items"][0]["kind"] == "requester_replied"


async def test_adding_a_watcher_twice(live, engine):
    """A double click was a server error."""
    t = await open_ticket(live)
    watcher = {"user_id": live.ids["contributor"]}
    first = insert(Watcher).values(ticket_id=t["id"], **watcher)
    second = live.call("user", "POST", f"/api/tickets/{t['key']}/watchers", json=watcher)
    resp = await after_someone_else(engine, second, lock(t), first)
    assert resp.status_code == 200 and len(resp.json()["watchers"]) == 1


async def test_auto_close_leaves_a_ticket_that_is_being_reopened(live, sessions, engine):
    t = await open_ticket(live, body=PROBLEM)
    fixed = {"resolution_category_id": await category_id(live, "Fixed"), "root_cause": "x"}
    assert (await move(live, "contributor", t["key"], "resolved", **fixed)).status_code == 200
    now = datetime.now(UTC) + timedelta(days=30)

    async def close() -> int:
        async with sessions() as session:
            return await auto_close(session, make_settings(), now)

    async with engine.connect() as other:
        await other.execute(
            update(Ticket)
            .where(Ticket.id == t["id"])
            .values(status="in_progress", resolved_at=None)
        )
        closing = asyncio.create_task(close())
        await asyncio.wait({closing}, timeout=1)
        await other.commit()
    assert await closing == 0
    assert (await ticket_row(sessions, t)).status == "in_progress"


@pytest.mark.parametrize("verb", ["approve", "reject"])
async def test_a_proposed_change_is_decided_once(live, sessions, engine, verb):
    """Approving a change that was just approved put it back in the queue, so the agent could
    make it twice."""
    await add_connector(live, "bitbucket", bitbucket(), {"token": "t0k"})
    t = await open_ticket(live)
    async with sessions() as session:
        run = AgentRun(ticket_id=t["id"], status="succeeded", trigger="manual")
        session.add(run)
        await session.flush()
        action = AgentAction(
            number=1, run_id=run.id, ticket_id=t["id"], connector="bitbucket",
            connector_type="bitbucket", tool="bitbucket_open_pr", target="SHOP/checkout-api",
            summary="Open a pull request", payload={}, status="proposed",
            approval_mode="required",
        )  # fmt: skip
        session.add(action)
        await session.commit()
    done = update(AgentAction).where(AgentAction.id == action.id).values(status="done")
    decide = live.call("contributor", "POST", f"/api/agent/actions/{action.id}/{verb}")
    resp = await after_someone_else(engine, decide, done)
    assert resp.status_code == 409 and "already done" in resp.text


async def test_two_people_start_a_diagnosis(live, engine):
    t = await open_ticket(live)
    first = insert(AgentRun).values(ticket_id=t["id"], status="queued", trigger="manual")
    second = live.call("contributor", "POST", f"/api/tickets/{t['key']}/agent/runs")
    resp = await after_someone_else(engine, second, lock(t), first)
    assert resp.status_code == 409 and "already running" in resp.text
