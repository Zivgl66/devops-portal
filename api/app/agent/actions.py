"""Changes the agent proposes: a pull request from its own branch, a Jenkins job run.

A write tool never changes anything when the model calls it. It validates the request against
the connector's allowlist, writes an AgentAction ("proposed") and tells the model so. A person
approves it on the ticket, and only then does it run, with the payload that was validated. A
connector (or one of its repo/job rules) can set approval_mode "auto": then it runs at once, still
inside the allowlist and the caps. Nothing here merges a pull request.

Caps: agent_max_actions_per_run, agent_max_actions_per_hour (all runs), the kill switch, and
proposals expire after agent_action_ttl_hours.
"""

import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatch
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.core import BUILDERS, Tool, ToolContext, ToolError, as_text

BRANCH_PREFIX = "portal-agent/"
ApprovalMode = Literal["required", "auto"]
SAFE_PATH = re.compile(r"^[\w.@+-]+(/[\w.@+-]+)*$")


class WriteRule(BaseModel):
    """One allowlist entry for changes: what it matches and, optionally, its own approval mode."""

    model_config = ConfigDict(extra="forbid")

    match: str = Field(min_length=1, description="Glob, e.g. SHOP/checkout-* or team/*")
    approval_mode: ApprovalMode | None = Field(None, description="Overrides the connector's")


class WritesConfig(BaseModel):
    """Fields every connector type with write tools shares."""

    allow_writes: bool = Field(
        False, description="Let the agent propose changes through this connector"
    )
    approval_mode: ApprovalMode = Field(
        "required", description="required = a person approves each change; auto = it runs at once"
    )


def rule_for(rules: list[WriteRule], target: str) -> WriteRule:
    for rule in rules:
        if fnmatch(target, rule.match):
            return rule
    allowed = ", ".join(r.match for r in rules) or "nothing (no write rules)"
    raise ToolError(f"{target} is not in this connector's write allowlist ({allowed})")


def mode_of(config: Any, rule: WriteRule | None) -> str:
    return (rule.approval_mode if rule else None) or getattr(config, "approval_mode", "required")


def check_files(changes: Any, max_files: int = 10) -> list[dict[str, str]]:
    """[{path, content}], relative paths, size-capped."""
    if not isinstance(changes, list) or not changes:
        raise ToolError("changes must be a non-empty list of {path, content}")
    if len(changes) > max_files:
        raise ToolError(f"at most {max_files} files per change")
    out, total = [], 0
    for c in changes:
        path, content = str((c or {}).get("path", "")).strip(), (c or {}).get("content")
        if not SAFE_PATH.match(path) or ".." in path.split("/") or path.startswith(".git/"):
            raise ToolError(f"invalid file path {path!r} (relative, no ..)")
        if not isinstance(content, str):
            raise ToolError(f"{path}: content must be the whole new file as text")
        total += len(content.encode())
        if total > 200_000:
            raise ToolError("the change is too large (200 kB at most)")
        out.append({"path": path, "content": content})
    return out


def branch_name(ctx: ToolContext) -> str:
    key = f"{ctx.prefix}-{ctx.ticket.number}".lower()
    return f"{BRANCH_PREFIX}{key}-{uuid.uuid4().hex[:6]}"


def pr_text(ctx: ToolContext, title: Any, description: Any) -> tuple[str, str]:
    title = str(title or "").strip()
    if not 3 <= len(title) <= 200:
        raise ToolError("title must be 3-200 characters")
    body = str(description or "").strip()[:6000]
    footer = (
        f"\n\n---\nProposed by the DevOps portal's diagnosis agent for "
        f"{ctx.prefix}-{ctx.ticket.number}. Review it like any other change."
    )
    return title, body + footer


@dataclass(frozen=True)
class Proposal:
    target: str  # "SHOP/checkout-api", "job shop/deploy"
    summary: str  # what a person approves
    payload: dict[str, Any]  # exactly what execute() will get
    approval_mode: str


Prepare = Callable[[ToolContext, Any, dict[str, Any]], Awaitable[Proposal]]
Execute = Callable[[Any, Any, dict[str, Any]], Awaitable[dict[str, Any]]]
Undo = Callable[[Any, Any, dict[str, Any], dict[str, Any]], Awaitable[str]]


@dataclass(frozen=True)
class WriteSpec:
    connector_type: str
    prepare: Prepare  # (ctx, resolved connector, args) -> Proposal; raises ToolError
    execute: Execute  # (client, config, payload) -> result (links, ids)
    undo: Undo | None = None  # (client, config, payload, result) -> what was undone


SPECS: dict[str, WriteSpec] = {}


def write_tool(
    name: str, description: str, input_schema: dict, spec: WriteSpec, label: str
) -> Tool:
    SPECS[name] = spec

    async def run(ctx: ToolContext, a: dict[str, Any]) -> str:
        return await propose(ctx, name, a)

    return Tool(name, description, input_schema, run, connector_type=spec.connector_type,
                writes=True, label=label)  # fmt: skip


# --- proposing (inside a run) ------------------------------------------------------------------


async def propose(ctx: ToolContext, tool: str, a: dict[str, Any]) -> str:
    from app.models import AgentAction, Ticket
    from app.services.tickets import record

    spec = SPECS[tool]
    conn = ctx.resolved(spec.connector_type, a.get("connector"))
    if not getattr(conn.config, "allow_writes", False):
        raise ToolError(f"connector {conn.name!r} doesn't allow changes (allow_writes is off)")
    proposal = await spec.prepare(ctx, conn, a)
    settings, session = ctx.settings, ctx.session
    in_run = await session.scalar(
        select(func.count()).select_from(AgentAction).where(AgentAction.run_id == ctx.run_id)
    )
    if in_run >= settings.agent_max_actions_per_run:
        raise ToolError(f"this run already proposed {in_run} changes (the limit)")
    hour_ago = datetime.now(UTC) - timedelta(hours=1)
    recent = await session.scalar(
        select(func.count()).select_from(AgentAction).where(AgentAction.created_at > hour_ago)
    )
    if recent >= settings.agent_max_actions_per_hour:
        raise ToolError("the agent has proposed too many changes in the last hour; try later")
    action = AgentAction(
        number=in_run + 1, run_id=ctx.run_id, ticket_id=ctx.ticket.id, connector=conn.name,
        connector_type=spec.connector_type, tool=tool, target=proposal.target[:300],
        summary=proposal.summary, payload=proposal.payload, status="proposed",
        approval_mode=proposal.approval_mode,
    )  # fmt: skip
    session.add(action)
    ticket = await session.get(Ticket, ctx.ticket.id)
    record(session, ticket, None, "agent_action", {"action": action.number, "status": "proposed",
           "summary": proposal.summary[:300]}, internal=True, touch=False)  # fmt: skip
    await session.commit()
    if proposal.approval_mode == "auto":
        await execute(session, settings, action, None, ctx.transports)
        if action.status != "done":
            raise ToolError(f"change #{action.number} failed: {action.error}")
        return (f"Change #{action.number} was made (this connector runs changes without "
                f"approval): {proposal.summary}\nResult: {as_text(action.result)}")  # fmt: skip
    return (
        f"Proposed change #{action.number}: {proposal.summary}\n"
        "It has NOT been made: a person must approve it on the ticket first. Say so in your "
        "answer and refer to it as change #" + str(action.number) + "."
    )


# --- deciding (people, through the API) --------------------------------------------------------


class ActionError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code, self.message = status_code, message


async def _connector(session: AsyncSession, settings: Any, action: Any) -> Any:
    from app.connectors import store

    for c in await store.load_all(session, settings):
        if c.name == action.connector and c.type == action.connector_type:
            if not c.enabled or c.error:
                raise ActionError(409, f"connector {c.name} is disabled or broken")
            if not getattr(c.config, "allow_writes", False):
                raise ActionError(409, f"connector {c.name} no longer allows changes")
            return c
    raise ActionError(409, f"connector {action.connector} no longer exists")


async def _event(session: AsyncSession, action: Any, user_id: Any, status: str) -> None:
    from app.models import Ticket
    from app.services.tickets import record

    ticket = await session.get(Ticket, action.ticket_id)
    record(session, ticket, user_id, "agent_action", {"action": action.number, "status": status,
           "summary": action.summary[:300]}, internal=True, touch=False)  # fmt: skip


def expired(action: Any, settings: Any) -> bool:
    age = datetime.now(UTC) - action.created_at
    return action.status == "proposed" and age > timedelta(hours=settings.agent_action_ttl_hours)


async def execute(
    session: AsyncSession, settings: Any, action: Any, user_id: Any, transports: dict | None
) -> None:
    """Run an approved (or auto) action; it ends done or failed. Commits."""
    from app.agent.runner import agent_enabled

    if not await agent_enabled(session):
        raise ActionError(409, "the diagnosis agent is switched off")
    conn = await _connector(session, settings, action)
    spec = SPECS[action.tool]
    now = datetime.now(UTC)
    if user_id is not None:
        action.decided_by_id, action.decided_at = user_id, now
    action.status = "running"
    await session.commit()
    client = BUILDERS[action.connector_type](
        conn.config, conn.secrets, (transports or {}).get(action.connector_type)
    )
    try:
        action.result = await spec.execute(client, conn.config, dict(action.payload))
        action.status, action.error = "done", None
    except ToolError as exc:
        action.status, action.error = "failed", str(exc)[:2000]
    finally:
        close = getattr(client, "aclose", None)
        if close is not None:
            await close()
    action.finished_at = datetime.now(UTC)
    await _event(session, action, user_id, action.status)
    await session.commit()


async def reject(session: AsyncSession, action: Any, user_id: Any) -> None:
    action.status, action.decided_by_id, action.decided_at = "rejected", user_id, datetime.now(UTC)
    await _event(session, action, user_id, "rejected")
    await session.commit()


async def undo(
    session: AsyncSession, settings: Any, action: Any, user_id: Any, transports: dict | None
) -> str:
    spec = SPECS[action.tool]
    if spec.undo is None:
        raise ActionError(409, "this kind of change can't be undone from the portal")
    conn = await _connector(session, settings, action)
    client = BUILDERS[action.connector_type](
        conn.config, conn.secrets, (transports or {}).get(action.connector_type)
    )
    try:
        message = await spec.undo(client, conn.config, dict(action.payload), action.result or {})
    except ToolError as exc:
        raise ActionError(502, str(exc)) from exc
    finally:
        close = getattr(client, "aclose", None)
        if close is not None:
            await close()
    action.status, action.undone_by_id, action.undone_at = "undone", user_id, datetime.now(UTC)
    action.result = {**(action.result or {}), "undo": message}
    await _event(session, action, user_id, "undone")
    await session.commit()
    return message
