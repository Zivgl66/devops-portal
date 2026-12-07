"""The bell: in-app notifications, a live stream, and email preferences."""

import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select, update

from app.auth.deps import CurrentUserDep, SessionDep
from app.models import Notification, Ticket, User
from app.services.hub import NotificationHub
from app.services.notify import CATEGORIES

router = APIRouter(prefix="/api", tags=["notifications"])

KEEPALIVE_SECONDS = 25
FALLBACK_POLL_SECONDS = 30  # when the hub isn't connected, wake up anyway


class NotificationOut(BaseModel):
    id: int
    kind: str
    title: str
    body: str
    ticket_key: str | None
    created_at: datetime
    read: bool


class NotificationList(BaseModel):
    items: list[NotificationOut]
    unread: int


async def _unread(session: SessionDep, user_id: uuid.UUID) -> int:
    return (
        await session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        )
        or 0
    )


@router.get("/notifications")
async def list_notifications(
    request: Request,
    user: CurrentUserDep,
    session: SessionDep,
    limit: int = Query(30, ge=1, le=100),
) -> NotificationList:
    prefix = request.app.state.settings.ticket_prefix
    rows = await session.execute(
        select(Notification, Ticket.number)
        .outerjoin(Ticket, Ticket.id == Notification.ticket_id)
        .where(Notification.user_id == user.id)
        .order_by(Notification.id.desc())
        .limit(limit)
    )
    items = [
        NotificationOut(
            id=n.id,
            kind=n.kind,
            title=n.title,
            body=n.body,
            ticket_key=f"{prefix}-{number}" if number else None,
            created_at=n.created_at,
            read=n.read_at is not None,
        )
        for n, number in rows.all()
    ]
    return NotificationList(items=items, unread=await _unread(session, user.id))


@router.post("/notifications/{notification_id}/read")
async def mark_read(notification_id: int, user: CurrentUserDep, session: SessionDep) -> dict:
    result = await session.execute(
        update(Notification)
        .where(Notification.id == notification_id, Notification.user_id == user.id)
        .values(read_at=func.coalesce(Notification.read_at, datetime.now(UTC)))
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise HTTPException(404, "notification not found")
    await session.commit()
    return {"unread": await _unread(session, user.id)}


@router.post("/notifications/read-all")
async def mark_all_read(user: CurrentUserDep, session: SessionDep) -> dict:
    await session.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=datetime.now(UTC))
    )
    await session.commit()
    return {"unread": 0}


@router.get("/notifications/stream")
async def stream(request: Request, user: CurrentUserDep) -> StreamingResponse:
    """Server-sent events: `event: notification` whenever something new arrives for this user.

    The browser reads it with fetch (EventSource can't send the bearer token) and then refetches.
    """
    hub: NotificationHub | None = request.app.state.hub

    async def events() -> AsyncIterator[str]:
        yield "retry: 5000\n\nevent: ready\ndata: {}\n\n"
        async with contextlib.AsyncExitStack() as stack:
            queue = await stack.enter_async_context(hub.subscribe(user.id)) if hub else None
            while not await request.is_disconnected():
                try:
                    if queue is None:
                        await asyncio.sleep(FALLBACK_POLL_SECONDS)
                        yield "event: notification\ndata: {}\n\n"
                        continue
                    async with asyncio.timeout(KEEPALIVE_SECONDS):
                        await queue.get()
                    while not queue.empty():  # coalesce bursts into one event
                        queue.get_nowait()
                    payload = json.dumps({"at": datetime.now(UTC).isoformat()})
                    yield f"event: notification\ndata: {payload}\n\n"
                except TimeoutError:
                    yield ": keepalive\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- email preferences -------------------------------------------------------------------------


class EmailPref(BaseModel):
    key: str
    label: str
    enabled: bool


class EmailPrefsIn(BaseModel):
    prefs: dict[str, bool]


def _prefs_for(user: User, team: bool) -> list[EmailPref]:
    prefs = user.email_prefs or {}
    return [
        EmailPref(key=c.key, label=c.label, enabled=prefs.get(c.key, True))
        for c in CATEGORIES
        if team or not c.team_only
    ]


@router.get("/me/email-prefs")
async def get_email_prefs(user: CurrentUserDep, session: SessionDep) -> list[EmailPref]:
    row = await session.get(User, user.id)
    assert row is not None
    return _prefs_for(row, user.role.value != "user")


@router.put("/me/email-prefs")
async def set_email_prefs(
    body: EmailPrefsIn, user: CurrentUserDep, session: SessionDep
) -> list[EmailPref]:
    known = {c.key for c in CATEGORIES}
    unknown = set(body.prefs) - known
    if unknown:
        raise HTTPException(422, f"unknown categories: {', '.join(sorted(unknown))}")
    row = await session.get(User, user.id)
    assert row is not None
    row.email_prefs = {**(row.email_prefs or {}), **body.prefs}
    await session.commit()
    return _prefs_for(row, user.role.value != "user")
