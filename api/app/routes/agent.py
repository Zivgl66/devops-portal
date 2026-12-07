"""The diagnosis agent on a ticket: start a run, watch its steps, cancel, rate, share. Team only.

Admins also get the kill switch and a list of recent runs.
"""

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent import runner
from app.auth.deps import AdminDep, ContributorDep, SessionDep
from app.models import AgentRun, AgentStep, Ticket
from app.services import tickets as svc
from app.services.tickets import ticket_key

router = APIRouter(prefix="/api", tags=["agent"])


class StepOut(BaseModel):
    seq: int
    kind: str
    tool: str | None
    input: dict[str, Any] | None
    output: str | None
    is_error: bool
    duration_ms: int | None
    created_at: datetime


class RunOut(BaseModel):
    id: uuid.UUID
    ticket: str
    status: str
    trigger: str
    requested_by: str | None
    model: str | None
    result: str | None
    error: str | None
    tool_calls: int
    input_tokens: int
    output_tokens: int
    rating: str | None
    shared: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    steps: list[StepOut] = []


class AgentState(BaseModel):
    enabled: bool  # the kill switch
    llm_configured: bool
    runs: list[RunOut]


def _run_out(run: AgentRun, prefix: str, steps: list[AgentStep] | None = None) -> RunOut:
    return RunOut(
        id=run.id,
        ticket=ticket_key(prefix, run.ticket.number),
        status=run.status,
        trigger=run.trigger,
        requested_by=run.requested_by.display_name if run.requested_by else None,
        model=run.model,
        result=run.result,
        error=run.error,
        tool_calls=run.tool_calls,
        input_tokens=run.input_tokens,
        output_tokens=run.output_tokens,
        rating=run.rating,
        shared=run.shared_comment_id is not None,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        steps=[StepOut.model_validate(s, from_attributes=True) for s in steps or []],
    )


async def _ticket(session: SessionDep, ref: str, user: ContributorDep) -> Ticket:
    number = svc.parse_ticket_ref(ref)
    if number is None:
        raise HTTPException(404, "ticket not found")
    try:
        return await svc.get_visible_ticket(session, number, user)
    except svc.TicketError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc


async def _run(session: SessionDep, run_id: uuid.UUID) -> AgentRun:
    run = await session.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    return run


async def _state(request: Request, session: SessionDep, ticket: Ticket) -> AgentState:
    prefix = request.app.state.settings.ticket_prefix
    runs = (
        (
            await session.scalars(
                select(AgentRun)
                .where(AgentRun.ticket_id == ticket.id)
                .order_by(AgentRun.created_at.desc())
                .limit(5)
                .execution_options(populate_existing=True)
            )
        )
        .unique()
        .all()
    )
    steps: dict[uuid.UUID, list[AgentStep]] = {r.id: [] for r in runs}
    if runs:
        for s in await session.scalars(
            select(AgentStep).where(AgentStep.run_id.in_(steps)).order_by(AgentStep.seq)
        ):
            steps[s.run_id].append(s)
    assistant = await request.app.state.runtime.get_assistant(session)
    return AgentState(
        enabled=await runner.agent_enabled(session),
        llm_configured=assistant.client is not None,
        runs=[_run_out(r, prefix, steps[r.id]) for r in runs],
    )


@router.get("/tickets/{ref}/agent")
async def agent_state(
    ref: str, request: Request, user: ContributorDep, session: SessionDep
) -> AgentState:
    return await _state(request, session, await _ticket(session, ref, user))


@router.post("/tickets/{ref}/agent/runs", status_code=status.HTTP_201_CREATED)
async def start_run(
    ref: str, request: Request, user: ContributorDep, session: SessionDep
) -> AgentState:
    ticket = await _ticket(session, ref, user)
    assistant = await request.app.state.runtime.get_assistant(session)
    if assistant.client is None:
        raise HTTPException(503, "the LLM isn't configured")
    try:
        await runner.queue_run(session, ticket, user.id, "manual")
    except runner.RunError as exc:
        code = 409 if "already" in str(exc) else 503
        raise HTTPException(code, str(exc)) from exc
    await session.commit()
    return await _state(request, session, ticket)


@router.post("/agent/runs/{run_id}/cancel")
async def cancel_run(
    run_id: uuid.UUID, request: Request, user: ContributorDep, session: SessionDep
) -> AgentState:
    run = await _run(session, run_id)
    ticket = await _ticket(session, str(run.ticket.number), user)
    if run.status == "queued":
        run.status, run.error, run.finished_at = "cancelled", "cancelled", datetime.now(UTC)
    elif run.status == "running":
        run.status = "cancelling"  # the worker stops at its next step
    elif run.status != "cancelling":
        raise HTTPException(409, f"the run already {run.status}")
    svc.record(session, ticket, user.id, "agent_cancelled", {"run": str(run.id)}, internal=True,
               touch=False)  # fmt: skip
    await session.commit()
    return await _state(request, session, ticket)


class RatingIn(BaseModel):
    rating: Literal["up", "down"] | None


@router.post("/agent/runs/{run_id}/rating")
async def rate_run(
    run_id: uuid.UUID, body: RatingIn, request: Request, user: ContributorDep, session: SessionDep
) -> AgentState:
    run = await _run(session, run_id)
    ticket = await _ticket(session, str(run.ticket.number), user)
    if run.status != "succeeded":
        raise HTTPException(409, "only a finished diagnosis can be rated")
    run.rating, run.rated_by_id = body.rating, user.id
    await session.commit()
    return await _state(request, session, ticket)


class ShareIn(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)


@router.post("/agent/runs/{run_id}/share")
async def share_run(
    run_id: uuid.UUID, body: ShareIn, request: Request, user: ContributorDep, session: SessionDep
) -> AgentState:
    """Post the (edited) diagnosis as a public comment, in the Contributor's name."""
    run = await _run(session, run_id)
    ticket = await _ticket(session, str(run.ticket.number), user)
    if run.status != "succeeded":
        raise HTTPException(409, "only a finished diagnosis can be shared")
    if run.shared_comment_id is not None:
        raise HTTPException(409, "this diagnosis was already shared")
    if not body.body.strip():
        raise HTTPException(422, "the comment is empty")
    comment = await svc.add_comment(
        session, ticket, user, request.app.state.settings, body.body, internal=False
    )
    run = await _run(session, run_id)
    run.shared_comment_id = comment.id
    await session.commit()
    return await _state(request, session, ticket)


# --- admin --------------------------------------------------------------------------------------


class AdminAgent(BaseModel):
    enabled: bool
    runs: list[RunOut]


class KillSwitchIn(BaseModel):
    enabled: bool


async def _admin_state(request: Request, session: SessionDep) -> AdminAgent:
    prefix = request.app.state.settings.ticket_prefix
    runs = (
        (
            await session.scalars(
                select(AgentRun)
                .order_by(AgentRun.created_at.desc())
                .limit(50)
                .execution_options(populate_existing=True)
            )
        )
        .unique()
        .all()
    )
    return AdminAgent(
        enabled=await runner.agent_enabled(session), runs=[_run_out(r, prefix) for r in runs]
    )


@router.get("/agent")
async def recent_runs(request: Request, _: ContributorDep, session: SessionDep) -> AdminAgent:
    """The team's view: recent runs across tickets and whether the agent is on."""
    return await _admin_state(request, session)


@router.get("/admin/agent")
async def admin_agent(request: Request, _: AdminDep, session: SessionDep) -> AdminAgent:
    return await _admin_state(request, session)


@router.put("/admin/agent")
async def set_kill_switch(
    body: KillSwitchIn, request: Request, user: AdminDep, session: SessionDep
) -> AdminAgent:
    await runner.set_agent_enabled(session, body.enabled, user.id)
    await session.commit()
    return await _admin_state(request, session)
