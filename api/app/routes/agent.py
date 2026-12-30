"""The diagnosis agent on a ticket: start a run, watch its steps, cancel, rate, share, and decide
on the changes it proposed (approve, reject, undo). Team only.

Admins also get the kill switch and a list of recent runs.
"""

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent import actions, runner
from app.auth.deps import AdminDep, ContributorDep, SessionDep
from app.db import lock_row
from app.models import AgentAction, AgentRun, AgentStep, Ticket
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


class ActionOut(BaseModel):
    id: uuid.UUID
    number: int
    connector: str
    connector_type: str
    tool: str
    target: str
    summary: str
    payload: dict[str, Any]
    status: str
    approval_mode: str
    result: dict[str, Any] | None
    error: str | None
    decided_by: str | None
    decided_at: datetime | None
    undone_by: str | None
    undone_at: datetime | None
    created_at: datetime
    can_undo: bool


def _action_out(a: AgentAction, settings: Any) -> ActionOut:
    status = "expired" if actions.expired(a, settings) else a.status
    spec = actions.SPECS.get(a.tool)
    return ActionOut(
        id=a.id, number=a.number, connector=a.connector, connector_type=a.connector_type,
        tool=a.tool, target=a.target, summary=a.summary, payload=a.payload, status=status,
        approval_mode=a.approval_mode, result=a.result, error=a.error,
        decided_by=a.decided_by.display_name if a.decided_by else None, decided_at=a.decided_at,
        undone_by=a.undone_by.display_name if a.undone_by else None, undone_at=a.undone_at,
        created_at=a.created_at, can_undo=status == "done" and bool(spec and spec.undo),
    )  # fmt: skip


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
    actions: list[ActionOut] = []


class AgentState(BaseModel):
    enabled: bool  # the kill switch
    llm_configured: bool
    runs: list[RunOut]


def _run_out(
    run: AgentRun,
    prefix: str,
    steps: list[AgentStep] | None = None,
    acts: list[ActionOut] | None = None,
) -> RunOut:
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
        actions=acts or [],
    )


async def _ticket(
    session: SessionDep, ref: str, user: ContributorDep, *, lock: bool = False
) -> Ticket:
    number = svc.parse_ticket_ref(ref)
    if number is None:
        raise HTTPException(404, "ticket not found")
    try:
        return await svc.get_visible_ticket(session, number, user, lock=lock)
    except svc.TicketError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc


async def _run(session: SessionDep, run_id: uuid.UUID, *, lock: bool = False) -> AgentRun:
    if lock:  # two people may press the button at the same moment
        await lock_row(session, AgentRun, AgentRun.id == run_id)
    run = await session.get(AgentRun, run_id, populate_existing=lock)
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
    acts: dict[uuid.UUID, list[ActionOut]] = {r.id: [] for r in runs}
    if runs:
        settings = request.app.state.settings
        for a in (
            await session.scalars(
                select(AgentAction)
                .where(AgentAction.run_id.in_(acts))
                .order_by(AgentAction.number)
                .execution_options(populate_existing=True)
            )
        ).unique():
            acts[a.run_id].append(_action_out(a, settings))
    assistant = await request.app.state.runtime.get_assistant(session)
    return AgentState(
        enabled=await runner.agent_enabled(session),
        llm_configured=assistant.client is not None,
        runs=[_run_out(r, prefix, steps[r.id], acts[r.id]) for r in runs],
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
    ticket = await _ticket(session, ref, user, lock=True)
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
    run = await _run(session, run_id, lock=True)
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
    run = await _run(session, run_id, lock=True)
    ticket = await _ticket(session, str(run.ticket.number), user, lock=True)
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


# --- proposed changes ---------------------------------------------------------------------------


async def _action(
    session: SessionDep, action_id: uuid.UUID, user: Any
) -> tuple[AgentAction, Ticket]:
    # one decision at a time: approving twice would make the change twice
    await lock_row(session, AgentAction, AgentAction.id == action_id)
    action = await session.get(AgentAction, action_id, populate_existing=True)
    if action is None:
        raise HTTPException(404, "change not found")
    run = await _run(session, action.run_id)
    return action, await _ticket(session, str(run.ticket.number), user)


async def _finish(request: Request, session: SessionDep, action: AgentAction) -> None:
    """The agent container makes the change (they share only Postgres). Wait a little for it so
    the answer usually shows the outcome; the card keeps polling while it's still pending.
    Tests set app.state.agent_inline to do the agent's part right here."""
    settings = request.app.state.settings
    if getattr(request.app.state, "agent_inline", False):
        claimed = await actions.claim(session)
        if claimed is not None:
            transports = getattr(request.app.state, "agent_transports", None) or {}
            await actions.perform(session, settings, claimed, transports)
        return
    loop = asyncio.get_running_loop()
    deadline = loop.time() + settings.agent_action_wait_seconds
    while action.status in actions.PENDING and loop.time() < deadline:
        await asyncio.sleep(0.5)
        await session.refresh(action)


@router.post("/agent/actions/{action_id}/approve")
async def approve_action(
    action_id: uuid.UUID, request: Request, user: ContributorDep, session: SessionDep
) -> AgentState:
    """Approve a proposed change. The agent container makes it; this waits briefly for the
    outcome (done or failed)."""
    settings = request.app.state.settings
    action, ticket = await _action(session, action_id, user)
    if actions.expired(action, settings):
        raise HTTPException(409, "this proposal expired; run the diagnosis again")
    if action.status != "proposed":
        raise HTTPException(409, f"this change is already {action.status}")
    try:
        await actions.approve(session, settings, action, user.id)
    except actions.ActionError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    await _finish(request, session, action)
    return await _state(request, session, ticket)


@router.post("/agent/actions/{action_id}/reject")
async def reject_action(
    action_id: uuid.UUID, request: Request, user: ContributorDep, session: SessionDep
) -> AgentState:
    action, ticket = await _action(session, action_id, user)
    if action.status != "proposed":
        raise HTTPException(409, f"this change is already {action.status}")
    await actions.reject(session, action, user.id)
    return await _state(request, session, ticket)


@router.post("/agent/actions/{action_id}/undo")
async def undo_action(
    action_id: uuid.UUID, request: Request, user: ContributorDep, session: SessionDep
) -> AgentState:
    """Decline/abandon the pull request and delete the agent's branch, or cancel the Jenkins
    run (done by the agent container). Merged pull requests are not reverted."""
    action, ticket = await _action(session, action_id, user)
    if action.status != "done":
        raise HTTPException(409, "only a change that was made can be undone")
    try:
        await actions.request_undo(session, action, user.id)
    except actions.ActionError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    await _finish(request, session, action)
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
