"""The metrics dashboard (Contributors and Admins). Numbers come from app/services/metrics.py."""

import csv
import io
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from app.auth.deps import ContributorDep, SessionDep
from app.models import Service, Team, TicketType, User
from app.services import metrics
from app.services.metrics import Bucket, Filters

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])

DEFAULT_DAYS = 30
MAX_DAYS = 2 * 366
WEEKLY_AFTER_DAYS = 45  # longer ranges are bucketed by week unless asked otherwise


@dataclass(frozen=True)
class Query_:
    filters: Filters
    bucket: Bucket
    start: date
    end: date


def dashboard_query(
    from_: date | None = Query(None, alias="from", description="First day (UTC), inclusive"),
    to: date | None = Query(None, description="Last day (UTC), inclusive"),
    bucket: Bucket | None = Query(None, description="day or week; default depends on the range"),
    type_: str | None = Query(None, alias="type", max_length=40),
    team: uuid.UUID | None = None,
    service: uuid.UUID | None = None,
    priority: Literal["P1", "P2", "P3", "P4"] | None = None,
    assignee: str | None = Query(None, description="A user id, or 'none' for unassigned"),
) -> Query_:
    end_day = to or datetime.now(UTC).date()
    start_day = from_ or end_day - timedelta(days=DEFAULT_DAYS - 1)
    if start_day > end_day:
        raise HTTPException(422, "'from' must be on or before 'to'")
    days = (end_day - start_day).days + 1
    if days > MAX_DAYS:
        raise HTTPException(422, f"the date range can be at most {MAX_DAYS} days")
    who: uuid.UUID | Literal["none"] | None = None
    if assignee == "none":
        who = "none"
    elif assignee:
        try:
            who = uuid.UUID(assignee)
        except ValueError as exc:
            raise HTTPException(422, "assignee must be a user id or 'none'") from exc
    filters = Filters(
        start=datetime.combine(start_day, time.min, UTC),
        end=datetime.combine(end_day + timedelta(days=1), time.min, UTC),
        type_key=type_ or None,
        team_id=team,
        service_id=service,
        priority=priority,
        assignee=who,
    )
    return Query_(
        filters=filters,
        bucket=bucket or ("day" if days <= WEEKLY_AFTER_DAYS else "week"),
        start=start_day,
        end=end_day,
    )


def _prefix(request: Request) -> str:
    return request.app.state.settings.ticket_prefix


QueryDep = Depends(dashboard_query)


# --- filter choices --------------------------------------------------------------------------


class Option(BaseModel):
    value: str
    label: str


class Options(BaseModel):
    types: list[Option]
    teams: list[Option]
    services: list[Option]
    assignees: list[Option]


@router.get("/options")
async def options(_: ContributorDep, session: SessionDep) -> Options:
    """What the filter bar can offer (Contributors can't list teams through the admin API)."""
    types = await session.scalars(select(TicketType).order_by(TicketType.sort_order))
    teams = await session.scalars(select(Team).order_by(Team.name))
    services = await session.scalars(select(Service).order_by(Service.name))
    people = await session.scalars(
        select(User)
        .where(User.role.in_(("contributor", "admin")), User.is_active)
        .order_by(User.display_name)
    )
    return Options(
        types=[Option(value=t.key, label=t.name) for t in types],
        teams=[Option(value=str(t.id), label=t.name) for t in teams],
        services=[Option(value=str(s.id), label=s.name) for s in services.unique()],
        assignees=[Option(value=str(u.id), label=u.display_name) for u in people.unique()],
    )


# --- sections --------------------------------------------------------------------------------


class Section[T](BaseModel):
    start: date
    end: date
    data: T


@router.get("/volume")
async def volume(
    _: ContributorDep, session: SessionDep, q: Query_ = QueryDep
) -> Section[metrics.Volume]:
    data = await metrics.volume(session, q.filters, q.bucket)
    return Section(start=q.start, end=q.end, data=data)


@router.get("/why")
async def why(
    request: Request, _: ContributorDep, session: SessionDep, q: Query_ = QueryDep
) -> Section[metrics.Why]:
    data = await metrics.why(session, q.filters, _prefix(request))
    return Section(start=q.start, end=q.end, data=data)


@router.get("/speed")
async def speed(
    request: Request, _: ContributorDep, session: SessionDep, q: Query_ = QueryDep
) -> Section[metrics.Speed]:
    data = await metrics.speed(session, q.filters, _prefix(request), datetime.now(UTC))
    return Section(start=q.start, end=q.end, data=data)


@router.get("/people")
async def people(
    request: Request, _: ContributorDep, session: SessionDep, q: Query_ = QueryDep
) -> Section[metrics.People]:
    data = await metrics.people(session, q.filters, _prefix(request))
    return Section(start=q.start, end=q.end, data=data)


@router.get("/ai")
async def ai(_: ContributorDep, session: SessionDep, q: Query_ = QueryDep) -> Section[metrics.Ai]:
    data = await metrics.ai(session, q.filters)
    return Section(start=q.start, end=q.end, data=data)


# --- CSV -------------------------------------------------------------------------------------

Rows = list[dict[str, Any]]
Loader = Callable[[Any, Query_, str, datetime], Awaitable[Rows]]


def _dump(items: list[BaseModel]) -> Rows:
    return [item.model_dump() for item in items]


def _from(section: str, pick: Callable[[Any], Any]) -> Loader:
    async def load(session: Any, q: Query_, prefix: str, now: datetime) -> Rows:
        if section == "volume":
            data: Any = await metrics.volume(session, q.filters, q.bucket)
        elif section == "why":
            data = await metrics.why(session, q.filters, prefix)
        elif section == "speed":
            data = await metrics.speed(session, q.filters, prefix, now)
        elif section == "ai":
            data = await metrics.ai(session, q.filters)
        else:
            data = await metrics.people(session, q.filters, prefix)
        picked = pick(data)
        if isinstance(picked, dict):
            return [picked]
        return _dump(picked if isinstance(picked, list) else [picked])

    return load


async def _tickets(session: Any, q: Query_, prefix: str, now: datetime) -> Rows:
    return await metrics.ticket_rows(session, q.filters, prefix, now)


EXPORTS: dict[str, Loader] = {
    "tickets": _tickets,
    "volume": _from("volume", lambda d: d.series),
    "backlog-status": _from("volume", lambda d: d.by_status),
    "backlog-type": _from("volume", lambda d: d.by_type),
    "backlog-team": _from("volume", lambda d: d.by_team),
    "backlog-service": _from("volume", lambda d: d.by_service),
    "backlog-priority": _from("volume", lambda d: d.by_priority),
    "categories": _from("why", lambda d: d.categories),
    "top-services": _from("why", lambda d: d.top_services),
    "top-problems": _from("why", lambda d: d.top_problems),
    "root-causes": _from("why", lambda d: d.root_causes),
    "reopen": _from("why", lambda d: d.reopen),
    "mtta": _from("speed", lambda d: d.mtta),
    "mttr": _from("speed", lambda d: d.mttr),
    "sla": _from("speed", lambda d: d.sla),
    "aging": _from("speed", lambda d: d.aging),
    "oldest": _from("speed", lambda d: d.oldest),
    "time-in-status": _from("speed", lambda d: d.time_in_status),
    "load": _from("people", lambda d: d.load),
    "closed-by": _from("people", lambda d: d.closed_by),
    "working-on": _from("people", lambda d: d.working_on),
    "ai": _from("ai", lambda d: d.model_dump(exclude={"usage", "top_fixes"})),
    "ai-usage": _from("ai", lambda d: d.usage),
    "ai-top-fixes": _from("ai", lambda d: d.top_fixes),
}

ExportName = Literal[
    "tickets",
    "volume",
    "backlog-status",
    "backlog-type",
    "backlog-team",
    "backlog-service",
    "backlog-priority",
    "categories",
    "top-services",
    "top-problems",
    "root-causes",
    "reopen",
    "mtta",
    "mttr",
    "sla",
    "aging",
    "oldest",
    "time-in-status",
    "load",
    "closed-by",
    "working-on",
    "ai",
    "ai-usage",
    "ai-top-fixes",
]


def _cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value  # keep spreadsheets from running it as a formula
    return value


def to_csv(rows: Rows) -> str:
    buffer = io.StringIO()
    if rows:
        writer = csv.DictWriter(buffer, fieldnames=list(rows[0].keys()), lineterminator="\r\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _cell(v) for k, v in row.items()})
    return buffer.getvalue()


@router.get("/export/{name}.csv", response_class=Response)
async def export_csv(
    name: ExportName,
    request: Request,
    _: ContributorDep,
    session: SessionDep,
    q: Query_ = QueryDep,
) -> Response:
    """One table of the dashboard (or the filtered tickets themselves) as CSV."""
    rows = await EXPORTS[name](session, q, _prefix(request), datetime.now(UTC))
    filename = f"dashboard-{name}-{q.start.isoformat()}-to-{q.end.isoformat()}.csv"
    return Response(
        content="﻿" + to_csv(rows),  # BOM so Excel reads UTF-8
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
