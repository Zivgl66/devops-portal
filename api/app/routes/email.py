"""Email that hasn't gone out yet, for Admins. The background jobs send it (app/worker.py)."""

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import func, select, update

from app.auth.deps import AdminDep, SessionDep
from app.models import EmailOutbox
from app.worker import EMAIL_ATTEMPTS

router = APIRouter(prefix="/api/admin/email", tags=["admin"])

SHOWN = 100


class UnsentEmail(BaseModel):
    id: int
    to: str
    subject: str
    created_at: datetime
    attempts: int
    last_error: str | None
    next_attempt_at: datetime | None  # None: the portal has given up


class EmailStatus(BaseModel):
    backend: Literal["log", "smtp", "ses"]
    sender: str
    unsent: int
    items: list[UnsentEmail]  # the latest ones


@router.get("")
async def email_status(request: Request, _: AdminDep, session: SessionDep) -> EmailStatus:
    settings = request.app.state.settings
    unsent = EmailOutbox.sent_at.is_(None)
    rows = await session.scalars(
        select(EmailOutbox).where(unsent).order_by(EmailOutbox.id.desc()).limit(SHOWN)
    )
    return EmailStatus(
        backend=settings.email_backend,
        sender=settings.email_from,
        unsent=await session.scalar(select(func.count(EmailOutbox.id)).where(unsent)) or 0,
        items=[
            UnsentEmail(
                id=e.id,
                to=e.to_address,
                subject=e.subject,
                created_at=e.created_at,
                attempts=e.attempts,
                last_error=e.last_error,
                next_attempt_at=e.next_attempt_at if e.attempts < EMAIL_ATTEMPTS else None,
            )
            for e in rows
        ],
    )


@router.post("/retry")
async def retry_email(request: Request, admin: AdminDep, session: SessionDep) -> EmailStatus:
    """Try everything again on the next pass, including what the portal had given up on."""
    unsent = (
        select(EmailOutbox.id)
        .where(EmailOutbox.sent_at.is_(None))
        .with_for_update(skip_locked=True)  # the ones being sent right now are left alone
    )
    await session.execute(
        update(EmailOutbox)
        .where(EmailOutbox.id.in_(unsent))
        .values(attempts=0, next_attempt_at=datetime.now(UTC))
    )
    await session.commit()
    return await email_status(request, admin, session)
