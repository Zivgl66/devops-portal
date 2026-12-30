"""Dashboard metrics, computed from `tickets` and `ticket_events`.

Two kinds of numbers:

* **Flow** numbers cover the date range [start, end): tickets opened, tickets done, MTTA/MTTR,
  SLA compliance, resolution reasons, reopen rate, time in status and tickets closed per person.
* **Snapshot** numbers describe right now: the backlog, aging open tickets, open load per
  assignee and who is working on what. They ignore the date range but honour every other filter.

Definitions (the dashboard's tooltips repeat these):

* *Opened*: tickets created in the range.
* *Done*: status changes in the range into resolved, rejected or duplicate (one ticket that is
  resolved, reopened and resolved again counts twice: this is throughput), and tickets withdrawn by
  their requester. Those only count here, not in the reopen rate or in anyone's closed tickets.
* *MTTA*: first_response_at - created_at, over tickets created in the range that got a response.
* *MTTR*: resolved_at - created_at (wall clock), over tickets resolved in the range and not
  reopened since.
* *SLA compliance*: over tickets created in the range, met / (met + missed) per clock, using the
  stored due dates (they already include paused time). Rejected, duplicate and withdrawn tickets
  that never got there are left out, like the ticket page's "stopped" clock.
* *Reopen rate*: of the tickets that were done in the range, the share reopened afterwards.
* *Time in status*: built from the ticket's status_changed events, for tickets created in the
  range; a status the ticket is still in counts up to now.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    func,
    literal,
    literal_column,
    or_,
    select,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.types import BigInteger

from app.models import ResolutionCategory, Service, Team, Ticket, TicketEvent, TicketType, User
from app.services.tickets import OPEN_STATUSES, STATUS_LABEL, ticket_key

DONE_TARGETS = ("resolved", "rejected", "duplicate")
PRIORITIES = ("P1", "P2", "P3", "P4")
Bucket = Literal["day", "week"]

AGING_BUCKETS: list[tuple[str, timedelta | None]] = [
    ("< 1 day", timedelta(days=1)),
    ("1-3 days", timedelta(days=3)),
    ("3-7 days", timedelta(days=7)),
    ("1-4 weeks", timedelta(days=28)),
    ("> 4 weeks", None),
]


@dataclass(frozen=True)
class Filters:
    start: datetime  # inclusive, aware
    end: datetime  # exclusive, aware
    type_key: str | None = None
    team_id: uuid.UUID | None = None
    service_id: uuid.UUID | None = None
    priority: str | None = None
    assignee: uuid.UUID | Literal["none"] | None = None

    def clauses(self) -> list[ColumnElement[bool]]:
        """WHERE conditions on `tickets` for every filter except the date range."""
        out: list[ColumnElement[bool]] = []
        if self.type_key:
            out.append(
                Ticket.ticket_type_id.in_(
                    select(TicketType.id).where(TicketType.key == self.type_key)
                )
            )
        if self.team_id:
            out.append(Ticket.team_id == self.team_id)
        if self.service_id:
            out.append(Ticket.service_id == self.service_id)
        if self.priority:
            out.append(Ticket.priority == self.priority)
        if self.assignee == "none":
            out.append(Ticket.assignee_id.is_(None))
        elif self.assignee is not None:
            out.append(Ticket.assignee_id == self.assignee)
        return out

    def created_in_range(self) -> list[ColumnElement[bool]]:
        return [*self.clauses(), Ticket.created_at >= self.start, Ticket.created_at < self.end]


# --- response models -------------------------------------------------------------------------


class Count(BaseModel):
    key: str
    label: str
    count: int


class SeriesPoint(BaseModel):
    bucket: date
    opened: int
    done: int


class Volume(BaseModel):
    bucket: Bucket
    opened: int
    done: int
    open_now: int
    series: list[SeriesPoint]
    by_status: list[Count]
    by_type: list[Count]
    by_team: list[Count]
    by_service: list[Count]
    by_priority: list[Count]


class ServiceCount(BaseModel):
    service: str
    opened: int


class ProblemRow(BaseModel):
    service: str
    category: str
    count: int


class RootCause(BaseModel):
    key: str
    title: str
    service: str | None
    category: str | None
    root_cause: str | None
    resolved_at: datetime


class Reopen(BaseModel):
    done: int
    reopened: int
    rate: float | None


class Why(BaseModel):
    categories: list[Count]
    top_services: list[ServiceCount]
    top_problems: list[ProblemRow]
    root_causes: list[RootCause]
    reopen: Reopen


class Durations(BaseModel):
    key: str  # "all" or a priority
    count: int
    avg_seconds: float | None
    median_seconds: float | None
    p90_seconds: float | None


class SlaRow(BaseModel):
    priority: str
    response_met: int
    response_missed: int
    response_pending: int
    response_rate: float | None
    resolution_met: int
    resolution_missed: int
    resolution_pending: int
    resolution_rate: float | None


class AgingTicket(BaseModel):
    key: str
    title: str
    status: str
    priority: str
    assignee: str | None
    created_at: datetime
    age_seconds: float


class StatusTime(BaseModel):
    status: str
    label: str
    tickets: int
    avg_seconds: float
    total_seconds: float


class Speed(BaseModel):
    mtta: list[Durations]  # "all" first, then P1..P4
    mttr: list[Durations]
    sla: list[SlaRow]  # "all" first, then P1..P4
    aging: list[Count]
    oldest: list[AgingTicket]
    time_in_status: list[StatusTime]


class LoadRow(BaseModel):
    assignee_id: uuid.UUID | None
    assignee: str
    P1: int
    P2: int
    P3: int
    P4: int
    total: int


class ClosedRow(BaseModel):
    user_id: uuid.UUID | None
    name: str
    count: int


class WorkingRow(BaseModel):
    assignee: str
    key: str
    title: str
    status: str
    priority: str
    since: datetime


class People(BaseModel):
    load: list[LoadRow]
    closed_by: list[ClosedRow]
    working_on: list[WorkingRow]


# --- helpers ---------------------------------------------------------------------------------


def _epoch(expr: Any) -> Any:
    return func.extract("epoch", expr)


def _rate(good: int, bad: int) -> float | None:
    return round(good / (good + bad), 4) if good + bad else None


def bucket_starts(start: datetime, end: datetime, bucket: Bucket) -> list[date]:
    """Every bucket that overlaps [start, end), in UTC; weeks start on Monday."""
    first = start.date()
    if bucket == "week":
        first -= timedelta(days=first.weekday())
    step = timedelta(days=7 if bucket == "week" else 1)
    last = (end - timedelta(microseconds=1)).date()
    out = []
    day = first
    while day <= last:
        out.append(day)
        day += step
    return out


def _done_events(f: Filters, *, withdrawn: bool = False) -> Select[Any]:
    """Status changes into a done state in the range, for tickets matching the filters."""
    done = TicketEvent.data["to"].astext.in_(DONE_TARGETS)
    if withdrawn:
        done = or_(done, TicketEvent.data.has_key("withdrawn"))
    return (
        select(TicketEvent.ticket_id, TicketEvent.created_at, TicketEvent.actor_id)
        .join(Ticket, Ticket.id == TicketEvent.ticket_id)
        .where(
            TicketEvent.type == "status_changed",
            done,
            TicketEvent.created_at >= f.start,
            TicketEvent.created_at < f.end,
            *f.clauses(),
        )
    )


# --- volume ----------------------------------------------------------------------------------


async def _open_counts(
    session: AsyncSession, f: Filters, key: Any, label: Any, *joins: Any
) -> list[tuple[Any, Any, int]]:
    query = select(key, label, func.count()).select_from(Ticket)
    for target, on in joins:
        query = query.outerjoin(target, on)
    query = query.where(Ticket.status.in_(OPEN_STATUSES), *f.clauses()).group_by(key, label)
    return [(k, lbl, n) for k, lbl, n in (await session.execute(query)).all()]


def _sorted(rows: list[Count]) -> list[Count]:
    return sorted(rows, key=lambda c: (-c.count, c.label))


async def volume(session: AsyncSession, f: Filters, bucket: Bucket = "day") -> Volume:
    unit = literal_column("'week'" if bucket == "week" else "'day'")
    first = literal_column("1")
    opened_q = (
        select(func.date_trunc(unit, func.timezone("UTC", Ticket.created_at)), func.count())
        .where(*f.created_in_range())
        .group_by(first)
    )
    done_sub = _done_events(f, withdrawn=True).subquery()
    done_q = select(
        func.date_trunc(unit, func.timezone("UTC", done_sub.c.created_at)), func.count()
    ).group_by(first)
    opened = {row[0].date(): row[1] for row in (await session.execute(opened_q)).all()}
    done = {row[0].date(): row[1] for row in (await session.execute(done_q)).all()}
    series = [
        SeriesPoint(bucket=b, opened=opened.get(b, 0), done=done.get(b, 0))
        for b in bucket_starts(f.start, f.end, bucket)
    ]

    status_rows = await _open_counts(session, f, Ticket.status, Ticket.status)
    by_status_map = {k: n for k, _, n in status_rows}
    by_status = [
        Count(key=s, label=STATUS_LABEL[s], count=by_status_map.get(s, 0)) for s in OPEN_STATUSES
    ]
    prio_rows = {
        k: n for k, _, n in await _open_counts(session, f, Ticket.priority, Ticket.priority)
    }
    by_priority = [Count(key=p, label=p, count=prio_rows.get(p, 0)) for p in PRIORITIES]
    by_type = _sorted(
        [
            Count(key=k, label=lbl, count=n)
            for k, lbl, n in await _open_counts(
                session,
                f,
                TicketType.key,
                TicketType.name,
                (TicketType, TicketType.id == Ticket.ticket_type_id),
            )
        ]
    )
    by_team = _sorted(
        [
            Count(key=str(k) if k else "none", label=lbl or "No team", count=n)
            for k, lbl, n in await _open_counts(
                session, f, Team.id, Team.name, (Team, Team.id == Ticket.team_id)
            )
        ]
    )
    by_service = _sorted(
        [
            Count(key=str(k) if k else "none", label=lbl or "No service", count=n)
            for k, lbl, n in await _open_counts(
                session, f, Service.id, Service.name, (Service, Service.id == Ticket.service_id)
            )
        ]
    )
    return Volume(
        bucket=bucket,
        opened=sum(opened.values()),
        done=sum(done.values()),
        open_now=sum(c.count for c in by_status),
        series=series,
        by_status=by_status,
        by_type=by_type,
        by_team=by_team,
        by_service=by_service,
        by_priority=by_priority,
    )


# --- why -------------------------------------------------------------------------------------


def _resolved_in_range(f: Filters) -> list[ColumnElement[bool]]:
    return [
        *f.clauses(),
        Ticket.resolved_at.is_not(None),
        Ticket.resolved_at >= f.start,
        Ticket.resolved_at < f.end,
    ]


async def why(session: AsyncSession, f: Filters, prefix: str) -> Why:
    resolved = _resolved_in_range(f)
    cat_rows = await session.execute(
        select(ResolutionCategory.id, ResolutionCategory.name, func.count())
        .select_from(Ticket)
        .join(ResolutionCategory, ResolutionCategory.id == Ticket.resolution_category_id)
        .where(*resolved)
        .group_by(ResolutionCategory.id, ResolutionCategory.name)
    )
    categories = _sorted([Count(key=str(k), label=n, count=c) for k, n, c in cat_rows.all()])

    svc_rows = await session.execute(
        select(Service.name, func.count())
        .select_from(Ticket)
        .outerjoin(Service, Service.id == Ticket.service_id)
        .where(*f.created_in_range())
        .group_by(Service.name)
        .order_by(func.count().desc(), Service.name)
        .limit(10)
    )
    top_services = [ServiceCount(service=s or "No service", opened=n) for s, n in svc_rows.all()]

    prob_rows = await session.execute(
        select(Service.name, ResolutionCategory.name, func.count())
        .select_from(Ticket)
        .outerjoin(Service, Service.id == Ticket.service_id)
        .outerjoin(ResolutionCategory, ResolutionCategory.id == Ticket.resolution_category_id)
        .where(*resolved)
        .group_by(Service.name, ResolutionCategory.name)
        .order_by(func.count().desc(), Service.name, ResolutionCategory.name)
        .limit(10)
    )
    top_problems = [
        ProblemRow(service=s or "No service", category=c or "No category", count=n)
        for s, c, n in prob_rows.all()
    ]

    recent = await session.scalars(
        select(Ticket).where(*resolved).order_by(Ticket.resolved_at.desc()).limit(15)
    )
    root_causes = [
        RootCause(
            key=ticket_key(prefix, t.number),
            title=t.title,
            service=t.service.name if t.service else None,
            category=t.resolution_category.name if t.resolution_category else None,
            root_cause=t.root_cause,
            resolved_at=t.resolved_at,  # type: ignore[arg-type]
        )
        for t in recent
    ]

    done_sub = _done_events(f).subquery()
    first_done = (
        select(done_sub.c.ticket_id, func.min(done_sub.c.created_at).label("at"))
        .group_by(done_sub.c.ticket_id)
        .subquery()
    )
    reopened_exists = (
        select(TicketEvent.id)
        .where(
            TicketEvent.ticket_id == first_done.c.ticket_id,
            TicketEvent.type == "status_changed",
            TicketEvent.data.has_key("reopened"),
            TicketEvent.created_at > first_done.c.at,
        )
        .exists()
    )
    row = (
        await session.execute(
            select(func.count(), func.count().filter(reopened_exists)).select_from(first_done)
        )
    ).one()
    reopen = Reopen(
        done=row[0], reopened=row[1], rate=round(row[1] / row[0], 4) if row[0] else None
    )
    return Why(
        categories=categories,
        top_services=top_services,
        top_problems=top_problems,
        root_causes=root_causes,
        reopen=reopen,
    )


# --- speed -----------------------------------------------------------------------------------


async def _durations(
    session: AsyncSession, seconds: Any, where: list[ColumnElement[bool]]
) -> list[Durations]:
    def stats(key: Any) -> Select[Any]:
        return select(
            key,
            func.count(),
            func.avg(seconds),
            func.percentile_cont(0.5).within_group(seconds),
            func.percentile_cont(0.9).within_group(seconds),
        ).where(*where)

    overall = (await session.execute(stats(literal("all")))).one()
    per = {
        r[0]: r
        for r in (await session.execute(stats(Ticket.priority).group_by(Ticket.priority))).all()
    }

    def out(key: str, r: Any) -> Durations:
        if r is None or not r[1]:
            return Durations(
                key=key, count=0, avg_seconds=None, median_seconds=None, p90_seconds=None
            )
        return Durations(
            key=key,
            count=r[1],
            avg_seconds=round(float(r[2]), 1),
            median_seconds=round(float(r[3]), 1),
            p90_seconds=round(float(r[4]), 1),
        )

    return [out("all", overall), *(out(p, per.get(p)) for p in PRIORITIES)]


def _sla_counts(due: Any, done_at: Any, now: datetime) -> tuple[Any, Any, Any]:
    running = and_(
        done_at.is_(None), Ticket.status.in_(OPEN_STATUSES), Ticket.sla_paused_at.is_(None)
    )
    met = func.count().filter(due.is_not(None), done_at.is_not(None), done_at <= due)
    missed = func.count().filter(due.is_not(None), or_(done_at > due, and_(running, due <= now)))
    pending = func.count().filter(
        due.is_not(None),
        done_at.is_(None),
        Ticket.status.in_(OPEN_STATUSES),
        or_(Ticket.sla_paused_at.is_not(None), due > now),
    )
    return met, missed, pending


async def _sla(session: AsyncSession, f: Filters, now: datetime) -> list[SlaRow]:
    cols = [
        *_sla_counts(Ticket.response_due_at, Ticket.first_response_at, now),
        *_sla_counts(Ticket.resolution_due_at, Ticket.resolved_at, now),
    ]
    rows = {
        r[0]: r
        for r in (
            await session.execute(
                select(Ticket.priority, *cols)
                .where(*f.created_in_range())
                .group_by(Ticket.priority)
            )
        ).all()
    }

    def row(key: str, v: list[int]) -> SlaRow:
        return SlaRow(
            priority=key,
            response_met=v[0],
            response_missed=v[1],
            response_pending=v[2],
            response_rate=_rate(v[0], v[1]),
            resolution_met=v[3],
            resolution_missed=v[4],
            resolution_pending=v[5],
            resolution_rate=_rate(v[3], v[4]),
        )

    per = {p: list(rows[p][1:]) if p in rows else [0] * 6 for p in PRIORITIES}
    total = [sum(v[i] for v in per.values()) for i in range(6)]
    return [row("all", total), *(row(p, per[p]) for p in PRIORITIES)]


async def _time_in_status(session: AsyncSession, f: Filters, now: datetime) -> list[StatusTime]:
    scoped = select(Ticket.id, Ticket.created_at).where(*f.created_in_range()).cte("scoped")
    changes = union_all(
        select(
            scoped.c.id.label("ticket_id"),
            scoped.c.created_at.label("at"),
            literal_column("'new'").label("status"),
            literal_column("0").cast(BigInteger).label("seq"),
        ),
        select(
            TicketEvent.ticket_id,
            TicketEvent.created_at,
            TicketEvent.data["to"].astext,
            TicketEvent.id,
        )
        .join(scoped, scoped.c.id == TicketEvent.ticket_id)
        .where(TicketEvent.type == "status_changed"),
    ).subquery("changes")
    until = func.lead(changes.c.at).over(
        partition_by=changes.c.ticket_id, order_by=(changes.c.at, changes.c.seq)
    )
    segments = select(
        changes.c.ticket_id,
        changes.c.status,
        _epoch(func.coalesce(until, now) - changes.c.at).label("seconds"),
    ).subquery("segments")
    rows = await session.execute(
        select(
            segments.c.status,
            func.count(func.distinct(segments.c.ticket_id)),
            func.sum(segments.c.seconds),
        )
        .where(segments.c.status.in_((*OPEN_STATUSES, "resolved")))
        .group_by(segments.c.status)
    )
    found = {s: (n, float(total)) for s, n, total in rows.all()}
    out = []
    for status in (*OPEN_STATUSES, "resolved"):
        n, total = found.get(status, (0, 0.0))
        out.append(
            StatusTime(
                status=status,
                label=STATUS_LABEL[status],
                tickets=n,
                avg_seconds=round(total / n, 1) if n else 0.0,
                total_seconds=round(total, 1),
            )
        )
    return out


async def speed(session: AsyncSession, f: Filters, prefix: str, now: datetime) -> Speed:
    mtta = await _durations(
        session,
        _epoch(Ticket.first_response_at - Ticket.created_at),
        [*f.created_in_range(), Ticket.first_response_at.is_not(None)],
    )
    mttr = await _durations(
        session, _epoch(Ticket.resolved_at - Ticket.created_at), _resolved_in_range(f)
    )

    open_filter = [Ticket.status.in_(OPEN_STATUSES), *f.clauses()]
    age = now - Ticket.created_at
    # bucket index rather than label: bound parameters can't be repeated in GROUP BY
    bucket_col = case(
        *((age < upper, i) for i, (_, upper) in enumerate(AGING_BUCKETS) if upper is not None),
        else_=len(AGING_BUCKETS) - 1,
    )
    aging_rows = dict(
        (
            await session.execute(
                select(bucket_col, func.count()).where(*open_filter).group_by(literal_column("1"))
            )
        ).all()
    )
    aging = [
        Count(key=lbl, label=lbl, count=aging_rows.get(i, 0))
        for i, (lbl, _) in enumerate(AGING_BUCKETS)
    ]
    oldest_rows = await session.scalars(
        select(Ticket).where(*open_filter).order_by(Ticket.created_at).limit(10)
    )
    oldest = [
        AgingTicket(
            key=ticket_key(prefix, t.number),
            title=t.title,
            status=t.status,
            priority=t.priority,
            assignee=t.assignee.display_name if t.assignee else None,
            created_at=t.created_at,
            age_seconds=round((now - t.created_at).total_seconds(), 1),
        )
        for t in oldest_rows
    ]
    return Speed(
        mtta=mtta,
        mttr=mttr,
        sla=await _sla(session, f, now),
        aging=aging,
        oldest=oldest,
        time_in_status=await _time_in_status(session, f, now),
    )


# --- people ----------------------------------------------------------------------------------


async def people(session: AsyncSession, f: Filters, prefix: str) -> People:
    load_rows = await session.execute(
        select(User.id, User.display_name, Ticket.priority, func.count())
        .select_from(Ticket)
        .outerjoin(User, User.id == Ticket.assignee_id)
        .where(Ticket.status.in_(OPEN_STATUSES), *f.clauses())
        .group_by(User.id, User.display_name, Ticket.priority)
    )
    loads: dict[uuid.UUID | None, dict[str, Any]] = {}
    for uid, name, prio, n in load_rows.all():
        entry = loads.setdefault(
            uid,
            {"assignee_id": uid, "assignee": name or "Unassigned", **dict.fromkeys(PRIORITIES, 0)},
        )
        entry[prio] = n
    load = sorted(
        (LoadRow(**e, total=sum(e[p] for p in PRIORITIES)) for e in loads.values()),
        key=lambda r: (r.assignee_id is None, -r.total, r.assignee),
    )

    done_sub = _done_events(f).subquery()
    actor = aliased(User)
    closed_rows = await session.execute(
        select(actor.id, actor.display_name, func.count())
        .select_from(done_sub)
        .outerjoin(actor, actor.id == done_sub.c.actor_id)
        .group_by(actor.id, actor.display_name)
        .order_by(func.count().desc(), actor.display_name)
    )
    closed_by = [
        ClosedRow(user_id=uid, name=name or "Automatic", count=n)
        for uid, name, n in closed_rows.all()
    ]

    # when the ticket entered its current status: the latest status change, else creation
    entered = (
        select(func.max(TicketEvent.created_at))
        .where(TicketEvent.ticket_id == Ticket.id, TicketEvent.type == "status_changed")
        .scalar_subquery()
    )
    assignee = aliased(User)
    working = await session.execute(
        select(Ticket, func.coalesce(entered, Ticket.created_at))
        .join(assignee, assignee.id == Ticket.assignee_id)
        .where(Ticket.status.in_(("in_progress", "waiting_on_user")), *f.clauses())
        .order_by(assignee.display_name, Ticket.priority, Ticket.created_at)
        .limit(100)
    )
    working_on = [
        WorkingRow(
            assignee=t.assignee.display_name if t.assignee else "",
            key=ticket_key(prefix, t.number),
            title=t.title,
            status=t.status,
            priority=t.priority,
            since=since,
        )
        for t, since in working.unique().all()
    ]
    return People(load=load, closed_by=closed_by, working_on=working_on)


# --- the filtered ticket set (CSV) -------------------------------------------------------


async def ticket_rows(
    session: AsyncSession, f: Filters, prefix: str, now: datetime
) -> list[dict[str, Any]]:
    from app.services import sla

    rows = await session.scalars(
        select(Ticket).where(*f.created_in_range()).order_by(Ticket.created_at)
    )

    def secs(a: datetime | None, b: datetime | None) -> float | None:
        return round((a - b).total_seconds()) if a and b else None

    def clock_state(t: Ticket, which: Literal["response", "resolution"]) -> str:
        c = sla.clock(t, which, now)
        return c.state if c else ""

    return [
        {
            "key": ticket_key(prefix, t.number),
            "title": t.title,
            "type": t.ticket_type.name,
            "status": t.status,
            "priority": t.priority,
            "team": t.team.name if t.team else "",
            "service": t.service.name if t.service else "",
            "requester": t.requester.display_name,
            "assignee": t.assignee.display_name if t.assignee else "",
            "created_at": t.created_at.isoformat(),
            "first_response_at": t.first_response_at.isoformat() if t.first_response_at else "",
            "resolved_at": t.resolved_at.isoformat() if t.resolved_at else "",
            "closed_at": t.closed_at.isoformat() if t.closed_at else "",
            "time_to_first_response_seconds": secs(t.first_response_at, t.created_at),
            "time_to_resolve_seconds": secs(t.resolved_at, t.created_at),
            "response_sla": clock_state(t, "response"),
            "resolution_sla": clock_state(t, "resolution"),
            "resolution_category": t.resolution_category.name if t.resolution_category else "",
            "root_cause": t.root_cause or "",
        }
        for t in rows
    ]


# --- AI assistant (Phase 4) ----------------------------------------------------------------


class FeatureUsage(BaseModel):
    feature: str
    calls: int
    input_tokens: int
    output_tokens: int


class FixCount(BaseModel):
    title: str
    count: int


class Ai(BaseModel):
    suggestions_shown: int  # request-form lookups that showed at least one known fix
    deflections: int  # "This solved it": no ticket filed
    escalated: int  # "I still need help"
    deflection_rate: float | None  # deflections / suggestions_shown
    chats: int
    chat_questions: int
    rated_up: int
    rated_down: int
    helpful_rate: float | None  # up / (up + down)
    kb_approved: int  # right now
    kb_waiting_review: int  # drafts nobody has approved yet, right now
    usage: list[FeatureUsage]
    top_fixes: list[FixCount]


async def ai(session: AsyncSession, f: Filters) -> Ai:
    """Assistant numbers for the date range. Only the type filter applies (to lookups made from
    that ticket type's form); the others describe tickets, which these mostly aren't."""
    from app.models import AiSuggestion, ChatMessage, ChatSession, KbEntry, LlmUsage

    in_range = [AiSuggestion.created_at >= f.start, AiSuggestion.created_at < f.end]
    if f.type_key:
        in_range.append(AiSuggestion.type_key == f.type_key)
    shown, solved, escalated = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(AiSuggestion.outcome == "solved"),
                func.count().filter(AiSuggestion.outcome == "escalated"),
            ).where(*in_range)
        )
    ).one()
    chats = await session.scalar(
        select(func.count())
        .select_from(ChatSession)
        .where(ChatSession.created_at >= f.start, ChatSession.created_at < f.end)
    )
    msg_range = [ChatMessage.created_at >= f.start, ChatMessage.created_at < f.end]
    questions, up, down = (
        await session.execute(
            select(
                func.count().filter(ChatMessage.role == "user"),
                func.count().filter(ChatMessage.rating == "up"),
                func.count().filter(ChatMessage.rating == "down"),
            ).where(*msg_range)
        )
    ).one()
    kb = dict(
        (await session.execute(select(KbEntry.status, func.count()).group_by(KbEntry.status))).all()
    )
    usage_rows = await session.execute(
        select(
            LlmUsage.feature,
            func.count(),
            func.coalesce(func.sum(LlmUsage.input_tokens), 0),
            func.coalesce(func.sum(LlmUsage.output_tokens), 0),
        )
        .where(LlmUsage.created_at >= f.start, LlmUsage.created_at < f.end)
        .group_by(LlmUsage.feature)
        .order_by(LlmUsage.feature)
    )
    top = await session.execute(
        select(KbEntry.title, func.count())
        .select_from(AiSuggestion)
        .join(KbEntry, KbEntry.id == AiSuggestion.solved_entry_id)
        .where(*in_range, AiSuggestion.outcome == "solved")
        .group_by(KbEntry.id, KbEntry.title)
        .order_by(func.count().desc(), KbEntry.title)
        .limit(10)
    )
    return Ai(
        suggestions_shown=shown,
        deflections=solved,
        escalated=escalated,
        deflection_rate=round(solved / shown, 4) if shown else None,
        chats=chats or 0,
        chat_questions=questions,
        rated_up=up,
        rated_down=down,
        helpful_rate=_rate(up, down),
        kb_approved=kb.get("approved", 0),
        kb_waiting_review=kb.get("draft", 0),
        usage=[
            FeatureUsage(feature=r[0], calls=r[1], input_tokens=r[2], output_tokens=r[3])
            for r in usage_rows.all()
        ],
        top_fixes=[FixCount(title=t, count=n) for t, n in top.all()],
    )
