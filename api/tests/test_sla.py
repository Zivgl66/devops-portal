from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.models import Ticket, TicketEvent
from app.worker import check_sla
from tests.conftest import make_settings
from tests.test_notifications import inbox
from tests.test_tickets import PROBLEM, category_id, move, open_ticket


def ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


async def load(db, key: str) -> Ticket:
    async with db() as session:
        ticket = await session.scalar(select(Ticket).where(Ticket.number == int(key.split("-")[1])))
        assert ticket is not None
        return ticket


async def let_pass(db, ticket: dict, **time) -> None:
    """Move everything that happened to a ticket into the past, as if that much time went by."""
    by = timedelta(**time)
    async with db() as session:
        row = await session.get(Ticket, ticket["id"])
        for name in ("created_at", "updated_at", "first_response_at", "resolved_at", "closed_at",
                     "sla_paused_at", "response_due_at", "resolution_due_at"):  # fmt: skip
            if (value := getattr(row, name)) is not None:
                setattr(row, name, value - by)
        await session.execute(
            update(TicketEvent)
            .where(TicketEvent.ticket_id == row.id)
            .values(created_at=TicketEvent.created_at - by)
        )
        await session.commit()


async def test_due_dates_follow_priority(actors):
    t = await open_ticket(actors, body={**PROBLEM, "priority": "P1"})
    created = ts(t["created_at"])
    sla = t["sla_detail"]
    assert ts(sla["response"]["due_at"]) - created == timedelta(minutes=15)
    assert ts(sla["resolution"]["due_at"]) - created == timedelta(hours=4)
    assert sla["response"]["state"] == "ok" and not sla["paused"]
    # warn at 75%
    assert ts(sla["response"]["warn_at"]) - created == timedelta(minutes=11, seconds=15)
    # lists carry the headline clock
    listed = (await actors.call("contributor", "GET", "/api/tickets")).json()["items"][0]
    assert listed["sla"]["clock"] == "response" and listed["sla"]["state"] == "ok"


async def test_priority_change_recomputes(actors):
    t = await open_ticket(actors, body=PROBLEM)  # P3: 4h / 3d
    t = (await actors.call("contributor", "PATCH", f"/api/tickets/{t['key']}",
                           json={"priority": "P2"})).json()  # fmt: skip
    created = ts(t["created_at"])
    assert ts(t["sla_detail"]["resolution"]["due_at"]) - created == timedelta(days=1)


async def test_waiting_on_requester_pauses_the_clock(actors, db):
    t = await open_ticket(actors, body=PROBLEM)
    key = t["key"]
    before = ts(t["sla_detail"]["resolution"]["due_at"])
    t = (await move(actors, "contributor", key, "waiting_on_user", comment="?")).json()
    assert t["sla_detail"]["paused"] is True
    assert t["sla_detail"]["resolution"]["state"] == "paused"

    # pretend the requester took 30 minutes to answer
    async with db() as session:
        ticket = await session.get(Ticket, t["id"])
        ticket.sla_paused_at -= timedelta(minutes=30)
        await session.commit()
    t = (await actors.call("user", "POST", f"/api/tickets/{key}/comments",
                           json={"body": "here you go"})).json()  # fmt: skip
    assert t["sla_detail"]["paused"] is False
    shift = ts(t["sla_detail"]["resolution"]["due_at"]) - before
    assert timedelta(minutes=30) <= shift < timedelta(minutes=31)


@pytest.mark.parametrize("done", ["resolved", "closed", "rejected"])
async def test_a_reopened_ticket_goes_on_where_its_clock_stopped(actors, db, done):
    """The days a ticket was done used to count: it was in breach the moment it was reopened."""
    t = await open_ticket(actors, body={**PROBLEM, "priority": "P1"})  # 4h to resolve
    key = t["key"]
    await let_pass(db, t, hours=1)
    if done == "rejected":
        await move(actors, "contributor", key, "rejected", comment="Works as designed")
    else:
        fixed = {"resolution_category_id": await category_id(actors, "Fixed"), "root_cause": "x"}
        await move(actors, "contributor", key, "resolved", **fixed)
    if done == "closed":
        await let_pass(db, t, days=1)
        await move(actors, "user", key, "closed")
    await let_pass(db, t, days=5)

    to = "triaged" if done == "rejected" else "in_progress"
    t = (await move(actors, "contributor", key, to, comment="Still broken")).json()
    resolution = t["sla_detail"]["resolution"]
    assert resolution["state"] == "ok"
    left = ts(resolution["due_at"]) - datetime.now(UTC)
    assert timedelta(hours=2, minutes=59) < left <= timedelta(hours=3)
    async with db() as session:
        assert await check_sla(session, make_settings(), datetime.now(UTC)) == 0
        assert await check_sla(session, make_settings(), datetime.now(UTC) + left) == 1


async def test_a_late_first_response_stays_late(actors, db):
    """A pause or a lower priority afterwards moved its deadline and turned it into "met"."""
    t = await open_ticket(actors, body={**PROBLEM, "priority": "P1"})  # 15 min to respond
    key = t["key"]
    await let_pass(db, t, hours=1)
    t = (await move(actors, "contributor", key, "waiting_on_user", comment="Which one?")).json()
    assert t["sla_detail"]["response"]["state"] == "missed"
    await let_pass(db, t, hours=2)
    t = (await actors.call("user", "POST", f"/api/tickets/{key}/comments",
                           json={"body": "This one"})).json()  # fmt: skip
    assert t["sla_detail"]["response"]["state"] == "missed"
    t = (await actors.call("contributor", "PATCH", f"/api/tickets/{key}",
                           json={"priority": "P4"})).json()  # fmt: skip
    assert t["sla_detail"]["response"]["state"] == "missed"


async def test_first_response_meets_the_response_clock(actors):
    t = await open_ticket(actors, body={**PROBLEM, "priority": "P1"})
    t = (await actors.call("contributor", "POST", f"/api/tickets/{t['key']}/comments",
                           json={"body": "looking"})).json()  # fmt: skip
    assert t["sla_detail"]["response"]["state"] == "met"
    assert t["sla"]["clock"] == "resolution"


async def test_worker_warns_then_breaches_once(actors, db):
    t = await open_ticket(actors, body={**PROBLEM, "priority": "P1"})
    created = ts(t["created_at"])
    settings = make_settings()

    async with db() as session:
        assert await check_sla(session, settings, created + timedelta(minutes=5)) == 0
    async with db() as session:
        assert await check_sla(session, settings, created + timedelta(minutes=12)) == 1
    async with db() as session:  # already warned
        assert await check_sla(session, settings, created + timedelta(minutes=13)) == 0
    warning = (await inbox(actors, "contributor"))["items"][0]
    assert warning["kind"] == "sla_warning" and "needs a first response" in warning["title"]

    async with db() as session:
        assert await check_sla(session, settings, created + timedelta(minutes=16)) == 1
    async with db() as session:
        assert await check_sla(session, settings, created + timedelta(minutes=20)) == 0
    breach = (await inbox(actors, "admin"))["items"][0]
    assert breach["kind"] == "sla_breach"
    assert breach["title"] == f"SLA breached: {t['key']} missed its response target"
    ticket = await load(db, t["key"])
    assert ticket.response_breached_at is not None

    team_view = (await actors.call("contributor", "GET", f"/api/tickets/{t['key']}")).json()
    assert "sla_breached" in [a["type"] for a in team_view["activity"] if a["kind"] == "event"]
    user_view = (await actors.call("user", "GET", f"/api/tickets/{t['key']}")).json()
    assert "sla_breached" not in [a["type"] for a in user_view["activity"]]


async def test_paused_tickets_are_not_alerted(actors, db):
    t = await open_ticket(actors, body={**PROBLEM, "priority": "P1"})
    await move(actors, "contributor", t["key"], "waiting_on_user", comment="?")
    async with db() as session:
        assert (
            await check_sla(session, make_settings(), ts(t["created_at"]) + timedelta(hours=9)) == 0
        )


async def test_sla_policy_admin(actors):
    policies = (await actors.call("user", "GET", "/api/sla-policies")).json()
    assert [(p["priority"], p["response_minutes"]) for p in policies] == [
        ("P1", 15), ("P2", 60), ("P3", 240), ("P4", 1440)
    ]  # fmt: skip
    body = [{"priority": "P1", "response_minutes": 5, "resolution_minutes": 60}]
    assert (
        await actors.call("contributor", "PUT", "/api/admin/sla-policies", json=body)
    ).status_code == 403
    bad = [{"priority": "P1", "response_minutes": 60, "resolution_minutes": 5}]
    assert (
        await actors.call("admin", "PUT", "/api/admin/sla-policies", json=bad)
    ).status_code == 422
    saved = (await actors.call("admin", "PUT", "/api/admin/sla-policies", json=body)).json()
    assert saved[0]["response_minutes"] == 5 and saved[0]["updated_by"]["name"] == "Ada Admin"

    t = await open_ticket(actors, body={**PROBLEM, "priority": "P1"})
    due = ts(t["sla_detail"]["response"]["due_at"]) - ts(t["created_at"])
    assert due == timedelta(minutes=5)


async def test_background_work_does_not_count_as_activity(actors, db):
    """SLA bookkeeping must not bump updated_at (it orders the queue and the 'Updated' column)."""
    t = await open_ticket(actors, body={**PROBLEM, "priority": "P1"})
    async with db() as session:
        await check_sla(session, make_settings(), ts(t["created_at"]) + timedelta(minutes=20))
    assert (await load(db, t["key"])).response_breached_at is not None
    after = (await actors.call("contributor", "GET", f"/api/tickets/{t['key']}")).json()
    assert after["updated_at"] == t["updated_at"]
