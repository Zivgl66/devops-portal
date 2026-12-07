"""SLA targets per priority. Everyone can read them; Admins change them."""

from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.auth.deps import AdminDep, CurrentUserDep, SessionDep
from app.models import SlaPolicy
from app.schemas import Priority, UserRef

router = APIRouter(prefix="/api", tags=["sla"])


class SlaPolicyOut(BaseModel):
    priority: Priority
    response_minutes: int
    resolution_minutes: int
    updated_at: datetime
    updated_by: UserRef | None


class SlaPolicyIn(BaseModel):
    priority: Priority
    response_minutes: int = Field(ge=1, le=60 * 24 * 90)
    resolution_minutes: int = Field(ge=1, le=60 * 24 * 365)


def _out(p: SlaPolicy) -> SlaPolicyOut:
    return SlaPolicyOut(
        priority=p.priority,  # type: ignore[arg-type]
        response_minutes=p.response_minutes,
        resolution_minutes=p.resolution_minutes,
        updated_at=p.updated_at,
        updated_by=UserRef.of(p.updated_by),
    )


@router.get("/sla-policies")
async def list_policies(_: CurrentUserDep, session: SessionDep) -> list[SlaPolicyOut]:
    rows = await session.scalars(select(SlaPolicy).order_by(SlaPolicy.priority))
    return [_out(p) for p in rows.unique()]


@router.put("/admin/sla-policies")
async def save_policies(
    body: list[SlaPolicyIn], admin: AdminDep, session: SessionDep
) -> list[SlaPolicyOut]:
    """New targets apply to tickets opened from now on (and to tickets whose priority changes)."""
    for item in body:
        if item.resolution_minutes < item.response_minutes:
            raise HTTPException(422, f"{item.priority}: resolution can't be shorter than response")
        policy = await session.get(SlaPolicy, item.priority)
        if policy is None:
            policy = SlaPolicy(priority=item.priority)
            session.add(policy)
        if (policy.response_minutes, policy.resolution_minutes) != (
            item.response_minutes,
            item.resolution_minutes,
        ):
            policy.response_minutes = item.response_minutes
            policy.resolution_minutes = item.resolution_minutes
            policy.updated_by_id = admin.id
    await session.commit()
    rows = await session.scalars(
        select(SlaPolicy).order_by(SlaPolicy.priority).execution_options(populate_existing=True)
    )
    return [_out(p) for p in rows.unique()]
