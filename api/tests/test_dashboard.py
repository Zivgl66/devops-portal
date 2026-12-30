"""Dashboard metrics against a small hand-built dataset.

Every expected number below was worked out by hand from the fixture (see the comments next to
each ticket). A few are also re-checked with hand-written SQL.

Range: 2026-11-01 .. 2026-11-07 (UTC, so [Nov 1 00:00, Nov 8 00:00)). "Now" is Nov 8 00:00.
SLA targets are the seeded defaults: P1 15m/4h, P2 1h/24h, P3 4h/3d, P4 1d/10d.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select, text

from app.models import ResolutionCategory, Service, Team, Ticket, TicketEvent, TicketType, User
from app.models.catalog import FormVersion
from app.routes.dashboard import to_csv
from app.services import metrics
from app.services.metrics import Filters

START = datetime(2026, 11, 1, tzinfo=UTC)
END = datetime(2026, 11, 8, tzinfo=UTC)
NOW = END
SLA = {"P1": (15, 4 * 60), "P2": (60, 24 * 60), "P3": (240, 3 * 24 * 60), "P4": (1440, 14400)}


def at(day: int, hour: int = 0, minute: int = 0, month: int = 11) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


class World:
    def __init__(self) -> None:
        self.ids: dict[str, Any] = {}
        self.tickets: dict[str, Ticket] = {}


@pytest.fixture
async def world(db) -> World:
    w = World()
    async with db() as s:
        payments = Team(name="Payments-t")
        data = Team(name="Data-t")
        s.add_all([payments, data])
        await s.flush()
        alice = User(entra_oid="t-alice", display_name="Alice Ops", role="contributor")
        bob = User(entra_oid="t-bob", display_name="Bob Ops", role="contributor")
        req = User(
            entra_oid="t-req", display_name="Rita Requester", role="user", team_id=payments.id
        )
        api_gw = Service(name="api-gw")
        billing = Service(name="billing-db")
        s.add_all([alice, bob, req, api_gw, billing])
        await s.flush()
        types = {t.key: t for t in await s.scalars(select(TicketType))}
        forms = {f.ticket_type_id: f.id for f in await s.scalars(select(FormVersion))}
        cats = {c.name: c for c in await s.scalars(select(ResolutionCategory))}
        w.ids = {
            "alice": alice.id,
            "bob": bob.id,
            "payments": payments.id,
            "data": data.id,
            "api_gw": api_gw.id,
            "billing": billing.id,
        }

        def ticket(
            name: str,
            *,
            type_: str,
            prio: str,
            team: Team,
            service: Service | None,
            assignee: User | None,
            created: datetime,
            status: str,
            first_response: datetime | None = None,
            resolved: datetime | None = None,
            closed: datetime | None = None,
            category: str | None = None,
            root_cause: str | None = None,
            paused_at: datetime | None = None,
        ) -> Ticket:
            resp, reso = SLA[prio]
            t = Ticket(
                ticket_type_id=types[type_].id,
                form_version_id=forms[types[type_].id],
                title=f"ticket {name}",
                status=status,
                priority=prio,
                requester_id=req.id,
                team_id=team.id,
                service_id=service.id if service else None,
                assignee_id=assignee.id if assignee else None,
                created_at=created,
                updated_at=created,
                first_response_at=first_response,
                resolved_at=resolved,
                closed_at=closed,
                resolution_category_id=cats[category].id if category else None,
                root_cause=root_cause,
                response_due_at=created + timedelta(minutes=resp),
                resolution_due_at=created + timedelta(minutes=reso),
                sla_paused_at=paused_at,
            )
            s.add(t)
            w.tickets[name] = t
            return t

        # A: P1 problem. Response 10m (met), resolved after 2h (met), then closed.
        ticket(
            "A",
            type_="problem",
            prio="P1",
            team=payments,
            service=api_gw,
            assignee=alice,
            created=at(1, 10),
            status="closed",
            first_response=at(1, 10, 10),
            resolved=at(1, 12),
            closed=at(2, 12),
            category="Fixed",
            root_cause="bad deploy",
        )
        # B: P2 bug. Response 2h (missed). Resolved at 24h, reopened, resolved again at 72h.
        ticket(
            "B",
            type_="bug",
            prio="P2",
            team=payments,
            service=api_gw,
            assignee=bob,
            created=at(2, 9),
            status="resolved",
            first_response=at(2, 11),
            resolved=at(5, 9),
            category="Configuration change",
            root_cause="wrong limit",
        )
        # C: P3 problem, waiting on the requester since 2h in (paused, so not missed yet).
        ticket(
            "C",
            type_="problem",
            prio="P3",
            team=data,
            service=billing,
            assignee=alice,
            created=at(3),
            status="waiting_on_user",
            first_response=at(3, 2),
            paused_at=at(3, 2),
        )
        # D: P2 bug, nobody has touched it: both clocks missed.
        ticket(
            "D",
            type_="bug",
            prio="P2",
            team=data,
            service=None,
            assignee=None,
            created=at(6, 12),
            status="new",
        )
        # E: P4 problem in progress, responded after 1h.
        ticket(
            "E",
            type_="problem",
            prio="P4",
            team=payments,
            service=billing,
            assignee=bob,
            created=at(7, 6),
            status="in_progress",
            first_response=at(7, 7),
        )
        # F: P3 problem rejected after 1h.
        ticket(
            "F",
            type_="problem",
            prio="P3",
            team=payments,
            service=api_gw,
            assignee=None,
            created=at(4),
            status="rejected",
            first_response=at(4, 1),
        )
        # G: opened before the range, still in progress.
        ticket(
            "G",
            type_="problem",
            prio="P3",
            team=data,
            service=billing,
            assignee=alice,
            created=at(20, month=10),
            status="in_progress",
            first_response=at(20, 1, month=10),
        )
        # H: opened before the range, resolved inside it (MTTR 174h).
        ticket(
            "H",
            type_="bug",
            prio="P2",
            team=payments,
            service=billing,
            assignee=bob,
            created=at(25, month=10),
            status="resolved",
            first_response=at(25, 0, 30, month=10),
            resolved=at(1, 6),
            category="Fixed",
            root_cause="disk full",
        )
        await s.flush()

        def ev(name: str, when: datetime, frm: str, to: str, actor: User, **extra: Any) -> None:
            s.add(
                TicketEvent(
                    ticket_id=w.tickets[name].id,
                    actor_id=actor.id,
                    type="status_changed",
                    data={"from": frm, "to": to, **extra},
                    created_at=when,
                )
            )

        for t in w.tickets.values():
            s.add(
                TicketEvent(
                    ticket_id=t.id, actor_id=req.id, type="created", created_at=t.created_at
                )
            )
        ev("A", at(1, 10, 10), "new", "in_progress", alice)
        ev("A", at(1, 12), "in_progress", "resolved", alice)
        ev("A", at(2, 12), "resolved", "closed", req)
        ev("B", at(2, 11), "new", "triaged", bob)
        ev("B", at(2, 12), "triaged", "in_progress", bob)
        ev("B", at(3, 9), "in_progress", "resolved", bob)
        ev("B", at(4, 9), "resolved", "in_progress", req, reopened=True)
        ev("B", at(5, 9), "in_progress", "resolved", bob)
        ev("C", at(3, 2), "new", "waiting_on_user", alice)
        ev("E", at(7, 7), "new", "in_progress", bob)
        ev("F", at(4, 1), "new", "rejected", alice)
        ev("G", at(20, 1, month=10), "new", "in_progress", alice)
        ev("H", at(25, 0, 30, month=10), "new", "in_progress", bob)
        ev("H", at(1, 6), "in_progress", "resolved", bob)
        await s.commit()
    return w


def counts(rows: list[metrics.Count]) -> dict[str, int]:
    return {r.label: r.count for r in rows}


F = Filters(start=START, end=END)


# --- volume -----------------------------------------------------------------------------------


async def test_volume_by_day(db, world):
    async with db() as s:
        v = await metrics.volume(s, F, "day")
    assert (v.opened, v.done, v.open_now) == (6, 5, 4)
    assert [(p.bucket.day, p.opened, p.done) for p in v.series] == [
        (1, 1, 2),  # A opened; A and H resolved
        (2, 1, 0),
        (3, 1, 1),  # B resolved the first time
        (4, 1, 1),  # F rejected
        (5, 0, 1),  # B resolved again
        (6, 1, 0),
        (7, 1, 0),
    ]
    assert counts(v.by_status) == {
        "New": 1,
        "Triaged": 0,
        "In progress": 2,
        "Waiting on requester": 1,
    }
    assert counts(v.by_priority) == {"P1": 0, "P2": 1, "P3": 2, "P4": 1}
    assert [(c.key, c.count) for c in v.by_type] == [("problem", 3), ("bug", 1)]
    assert counts(v.by_team) == {"Data-t": 3, "Payments-t": 1}
    assert counts(v.by_service) == {"billing-db": 3, "No service": 1}


async def test_volume_by_week(db, world):
    async with db() as s:
        v = await metrics.volume(s, F, "week")
    # Nov 1 2026 is a Sunday, so it belongs to the week of Monday Oct 26
    assert [(p.bucket.isoformat(), p.opened, p.done) for p in v.series] == [
        ("2026-10-26", 1, 2),
        ("2026-11-02", 5, 3),
    ]


async def test_volume_matches_hand_written_sql(db, world):
    async with db() as s:
        v = await metrics.volume(s, F, "day")
        opened = await s.scalar(
            text("SELECT count(*) FROM tickets WHERE created_at >= :a AND created_at < :b"),
            {"a": START, "b": END},
        )
        done = await s.scalar(
            text(
                "SELECT count(*) FROM ticket_events WHERE type = 'status_changed'"
                " AND data->>'to' IN ('resolved', 'rejected', 'duplicate')"
                " AND created_at >= :a AND created_at < :b"
            ),
            {"a": START, "b": END},
        )
    assert (v.opened, v.done) == (opened, done) == (6, 5)


async def test_withdrawn_tickets(db, world):
    """D's requester gives up on it. It leaves the backlog, so it counts as done, but nobody on the
    team closed it, and there was no fix that could turn out not to work."""
    async with db() as s:
        before = [
            (await metrics.why(s, F, "OPS")).reopen,
            (await metrics.people(s, F, "OPS")).closed_by,
        ]
        ticket = await s.get(Ticket, world.tickets["D"].id)
        ticket.status, ticket.closed_at = "closed", at(7, 1)
        s.add(
            TicketEvent(
                ticket_id=ticket.id,
                actor_id=ticket.requester_id,
                type="status_changed",
                data={"from": "new", "to": "closed", "withdrawn": True},
                created_at=at(7, 1),
            )
        )
        await s.flush()
        v = await metrics.volume(s, F, "day")
        after = [
            (await metrics.why(s, F, "OPS")).reopen,
            (await metrics.people(s, F, "OPS")).closed_by,
        ]
    assert (v.done, v.open_now) == (6, 3) and v.series[6].done == 1
    assert after == before


@pytest.mark.parametrize(
    ("filters", "opened", "done", "open_now"),
    [
        ({"priority": "P2"}, 2, 3, 1),  # B, D opened; B twice + H done; D open
        ({"assignee": "none"}, 2, 1, 1),  # D, F opened; F rejected; D open
        ({"type_key": "bug"}, 2, 3, 1),  # B, D; B twice + H; D
        ({"team": "data"}, 2, 0, 3),  # C, D; nothing done; C, D, G open
        ({"service": "billing"}, 2, 1, 3),  # C, E; H; C, E, G
        ({"assignee": "alice"}, 2, 1, 2),  # A, C; A resolved (F is unassigned); C, G open
    ],
)
async def test_volume_filters(db, world, filters, opened, done, open_now):
    kwargs: dict[str, Any] = {}
    for key, value in filters.items():
        if key == "team":
            kwargs["team_id"] = world.ids[value]
        elif key == "service":
            kwargs["service_id"] = world.ids[value]
        elif key == "assignee" and value != "none":
            kwargs["assignee"] = world.ids[value]
        else:
            kwargs[key] = value
    async with db() as s:
        v = await metrics.volume(s, Filters(start=START, end=END, **kwargs), "day")
    assert (v.opened, v.done, v.open_now) == (opened, done, open_now)


# --- why --------------------------------------------------------------------------------------


async def test_why(db, world):
    async with db() as s:
        w = await metrics.why(s, F, "OPS")
    assert counts(w.categories) == {"Fixed": 2, "Configuration change": 1}
    assert [(r.service, r.opened) for r in w.top_services] == [
        ("api-gw", 3),
        ("billing-db", 2),
        ("No service", 1),
    ]
    assert [(r.service, r.category, r.count) for r in w.top_problems] == [
        ("api-gw", "Configuration change", 1),
        ("api-gw", "Fixed", 1),
        ("billing-db", "Fixed", 1),
    ]
    assert [r.title for r in w.root_causes] == ["ticket B", "ticket A", "ticket H"]
    assert w.root_causes[0].root_cause == "wrong limit"
    # done in range: A, B, F, H; reopened afterwards: B
    assert (w.reopen.done, w.reopen.reopened, w.reopen.rate) == (4, 1, 0.25)


# --- speed ------------------------------------------------------------------------------------


def durations(rows: list[metrics.Durations]) -> dict[str, tuple]:
    return {r.key: (r.count, r.avg_seconds, r.median_seconds, r.p90_seconds) for r in rows}


async def test_mtta(db, world):
    async with db() as s:
        sp = await metrics.speed(s, F, "OPS", NOW)
    # A 600s, B 7200s, C 7200s, E 3600s, F 3600s (D has no response; G, H are out of range)
    assert durations(sp.mtta) == {
        "all": (5, 4440.0, 3600.0, 7200.0),
        "P1": (1, 600.0, 600.0, 600.0),
        "P2": (1, 7200.0, 7200.0, 7200.0),
        "P3": (2, 5400.0, 5400.0, 6840.0),
        "P4": (1, 3600.0, 3600.0, 3600.0),
    }


async def test_mtta_matches_hand_written_sql(db, world):
    async with db() as s:
        sp = await metrics.speed(s, F, "OPS", NOW)
        avg = await s.scalar(
            text(
                "SELECT avg(extract(epoch FROM first_response_at - created_at)) FROM tickets"
                " WHERE created_at >= :a AND created_at < :b AND first_response_at IS NOT NULL"
            ),
            {"a": START, "b": END},
        )
    assert sp.mtta[0].avg_seconds == float(avg) == 4440.0


async def test_mttr(db, world):
    async with db() as s:
        sp = await metrics.speed(s, F, "OPS", NOW)
    # resolved in range: A 2h, B 72h (its second resolve), H 174h
    assert durations(sp.mttr) == {
        "all": (3, 297600.0, 259200.0, 552960.0),
        "P1": (1, 7200.0, 7200.0, 7200.0),
        "P2": (2, 442800.0, 442800.0, 589680.0),
        "P3": (0, None, None, None),
        "P4": (0, None, None, None),
    }


async def test_sla_compliance(db, world):
    async with db() as s:
        sp = await metrics.speed(s, F, "OPS", NOW)
    got = {
        r.priority: (
            r.response_met,
            r.response_missed,
            r.response_pending,
            r.response_rate,
            r.resolution_met,
            r.resolution_missed,
            r.resolution_pending,
            r.resolution_rate,
        )
        for r in sp.sla
    }
    assert got == {
        "all": (4, 2, 0, 0.6667, 1, 2, 2, 0.3333),
        "P1": (1, 0, 0, 1.0, 1, 0, 0, 1.0),  # A
        "P2": (0, 2, 0, 0.0, 0, 2, 0, 0.0),  # B late twice; D untouched
        "P3": (2, 0, 0, 1.0, 0, 0, 1, None),  # C paused; F rejected (not counted)
        "P4": (1, 0, 0, 1.0, 0, 0, 1, None),  # E still running
    }


async def test_aging(db, world):
    async with db() as s:
        sp = await metrics.speed(s, F, "OPS", NOW)
    assert counts(sp.aging) == {
        "< 1 day": 1,  # E
        "1-3 days": 1,  # D
        "3-7 days": 1,  # C
        "1-4 weeks": 1,  # G
        "> 4 weeks": 0,
    }
    assert [t.title for t in sp.oldest] == ["ticket G", "ticket C", "ticket D", "ticket E"]
    assert sp.oldest[0].age_seconds == 19 * 86400


async def test_time_in_status(db, world):
    async with db() as s:
        sp = await metrics.speed(s, F, "OPS", NOW)
    got = {r.status: (r.tickets, r.total_seconds, r.avg_seconds) for r in sp.time_in_status}
    assert got == {
        # A 600 + B 7200 + C 7200 + D 129600 + E 3600 + F 3600
        "new": (6, 151800.0, 25300.0),
        "triaged": (1, 3600.0, 3600.0),  # B
        # A 6600 + B 75600 + B 86400 (after the reopen) + E 61200
        "in_progress": (3, 229800.0, 76600.0),
        "waiting_on_user": (1, 424800.0, 424800.0),  # C, still waiting
        # A 86400 + B 86400 + B 226800 (still resolved)
        "resolved": (2, 399600.0, 199800.0),
    }


# --- people -----------------------------------------------------------------------------------


async def test_people(db, world):
    async with db() as s:
        p = await metrics.people(s, F, "OPS")
    assert [(r.assignee, r.P2, r.P3, r.P4, r.total) for r in p.load] == [
        ("Alice Ops", 0, 2, 0, 2),  # C, G
        ("Bob Ops", 0, 0, 1, 1),  # E
        ("Unassigned", 1, 0, 0, 1),  # D
    ]
    assert [(r.name, r.count) for r in p.closed_by] == [("Bob Ops", 3), ("Alice Ops", 2)]
    assert [(r.assignee, r.title, r.status) for r in p.working_on] == [
        ("Alice Ops", "ticket G", "in_progress"),
        ("Alice Ops", "ticket C", "waiting_on_user"),
        ("Bob Ops", "ticket E", "in_progress"),
    ]
    assert p.working_on[1].since == at(3, 2)


async def test_ticket_rows(db, world):
    async with db() as s:
        rows = await metrics.ticket_rows(s, F, "OPS", NOW)
    assert [r["title"] for r in rows] == [f"ticket {n}" for n in "ABCFDE"]
    a = rows[0]
    assert a["time_to_first_response_seconds"] == 600
    assert a["time_to_resolve_seconds"] == 7200
    assert (a["response_sla"], a["resolution_sla"]) == ("met", "met")
    assert rows[4]["response_sla"] == "breached"  # D


# --- API --------------------------------------------------------------------------------------


async def test_dashboard_is_team_only(actors):
    for path in ("volume", "why", "speed", "people", "options", "export/tickets.csv"):
        resp = await actors.call("user", "GET", f"/api/dashboard/{path}")
        assert resp.status_code == 403, path
    resp = await actors.call("contributor", "GET", "/api/dashboard/volume")
    assert resp.status_code == 200
    body = resp.json()
    assert (datetime.fromisoformat(body["end"]) - datetime.fromisoformat(body["start"])).days == 29
    assert body["data"]["bucket"] == "day" and len(body["data"]["series"]) == 30


async def test_dashboard_api_with_filters(actors, world):
    params = {"from": "2026-11-01", "to": "2026-11-07", "priority": "P2"}
    resp = await actors.call("admin", "GET", "/api/dashboard/volume", params=params)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert (data["opened"], data["done"]) == (2, 3)
    params = {"from": "2026-11-01", "to": "2026-11-07", "assignee": str(world.ids["alice"])}
    data = (await actors.call("admin", "GET", "/api/dashboard/people", params=params)).json()
    assert [r["assignee"] for r in data["data"]["load"]] == ["Alice Ops"]
    data = (
        await actors.call(
            "admin",
            "GET",
            "/api/dashboard/why",
            params={"from": "2026-11-01", "to": "2026-11-07", "type": "bug"},
        )
    ).json()
    assert data["data"]["reopen"] == {"done": 2, "reopened": 1, "rate": 0.5}  # B, H
    # long ranges default to weekly buckets
    data = (
        await actors.call(
            "admin",
            "GET",
            "/api/dashboard/volume",
            params={"from": "2026-09-01", "to": "2026-11-30"},
        )
    ).json()
    assert data["data"]["bucket"] == "week"


@pytest.mark.parametrize(
    "params",
    [
        {"from": "2026-11-08", "to": "2026-11-01"},
        {"from": "2020-01-01", "to": "2026-11-01"},
        {"assignee": "someone"},
        {"priority": "P9"},
    ],
)
async def test_dashboard_rejects_bad_filters(actors, params):
    resp = await actors.call("contributor", "GET", "/api/dashboard/volume", params=params)
    assert resp.status_code == 422


async def test_options(actors, world):
    data = (await actors.call("contributor", "GET", "/api/dashboard/options")).json()
    assert "Payments-t" in [t["label"] for t in data["teams"]]
    assert {"Alice Ops", "Bob Ops", "Cole Contributor"} <= {a["label"] for a in data["assignees"]}
    assert "Rita Requester" not in [a["label"] for a in data["assignees"]]
    assert [t["value"] for t in data["types"]][:2] == ["problem", "bug"]


async def test_csv_exports(actors, world):
    params = {"from": "2026-11-01", "to": "2026-11-07"}
    resp = await actors.call(
        "contributor", "GET", "/api/dashboard/export/tickets.csv", params=params
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "dashboard-tickets-2026-11-01-to-2026-11-07.csv" in resp.headers["content-disposition"]
    lines = resp.text.lstrip("﻿").splitlines()
    assert lines[0].startswith("key,title,type,status,priority")
    assert len(lines) == 7  # header + 6 tickets opened in the range

    resp = await actors.call("contributor", "GET", "/api/dashboard/export/sla.csv", params=params)
    lines = resp.text.lstrip("﻿").splitlines()
    assert lines[0].startswith("priority,response_met,response_missed")
    # the API uses the real clock, so only the response columns are stable here
    assert lines[1].startswith("all,4,2,0,0.6667,")

    resp = await actors.call(
        "contributor", "GET", "/api/dashboard/export/reopen.csv", params=params
    )
    assert resp.text.lstrip("﻿").splitlines() == ["done,reopened,rate", "4,1,0.25"]

    resp = await actors.call("contributor", "GET", "/api/dashboard/export/nope.csv")
    assert resp.status_code == 422


def test_csv_neutralises_formulas():
    out = to_csv([{"title": "=HYPERLINK(1)", "n": 1, "none": None}, {"title": "+1", "n": 2}])
    assert out.splitlines() == ["title,n,none", "'=HYPERLINK(1),1,", "'+1,2,"]
    assert to_csv([]) == ""


def test_bucket_starts():
    assert metrics.bucket_starts(START, END, "week") == [
        datetime(2026, 10, 26).date(),
        datetime(2026, 11, 2).date(),
    ]
    assert len(metrics.bucket_starts(START, END, "day")) == 7
