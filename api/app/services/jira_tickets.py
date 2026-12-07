"""Linking portal tickets to Jira Data Center issues."""

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import CurrentUser
from app.config import Settings
from app.forms import is_visible, parse_fields
from app.models import FormVersion, Ticket
from app.services.jira import JiraClient, JiraError, JiraIssue, normalize_key
from app.services.notify import key_of, ticket_url
from app.services.tickets import TicketError, is_team, record


def _require(client: JiraClient | None, user: CurrentUser) -> JiraClient:
    if not is_team(user):
        raise TicketError(403, "only the DevOps team can link Jira issues")
    if client is None:
        raise TicketError(409, "Jira isn't configured (PORTAL_JIRA_BASE_URL / PORTAL_JIRA_TOKEN)")
    return client


def _store(ticket: Ticket, issue: JiraIssue) -> None:
    ticket.jira_key = issue.key
    ticket.jira_status = issue.status
    ticket.jira_status_category = issue.status_category
    ticket.jira_assignee = issue.assignee
    ticket.jira_synced_at = datetime.now(UTC)


async def describe(session: AsyncSession, settings: Settings, ticket: Ticket) -> str:
    """The Jira description: what the requester wrote, their form answers, and a link back."""
    form = await session.get(FormVersion, ticket.form_version_id)
    lines = [ticket.description or "(no description)", ""]
    if form is not None:
        for field in parse_fields(form.fields):
            value = ticket.fields.get(field.key)
            if value in (None, "", []) or not is_visible(field, ticket.fields):
                continue
            labels = {o.value: o.label for o in field.options}
            shown = (
                ", ".join(labels.get(v, str(v)) for v in value)
                if isinstance(value, list)
                else labels.get(value, value)
            )
            lines.append(f"*{field.label}:* {shown}")
    team = f" ({ticket.team.name})" if ticket.team else ""
    lines += [
        "",
        f"Priority {ticket.priority} · requested by {ticket.requester.display_name}{team}",
        f"DevOps Portal: {ticket_url(settings, ticket)}",
    ]
    return "\n".join(lines)


async def create_issue(
    session: AsyncSession,
    ticket: Ticket,
    user: CurrentUser,
    settings: Settings,
    client: JiraClient | None,
    *,
    project: str,
    issue_type: str,
) -> None:
    jira = _require(client, user)
    if ticket.jira_key:
        raise TicketError(409, f"already linked to {ticket.jira_key}")
    try:
        key = await jira.create_issue(
            project=project.strip().upper(),
            issue_type=issue_type.strip(),
            summary=f"[{key_of(settings, ticket)}] {ticket.title}",
            description=await describe(session, settings, ticket),
        )
        issue = await jira.get_issue(key)
    except JiraError as exc:
        raise TicketError(502, str(exc)) from exc
    _store(ticket, issue or JiraIssue(key, ticket.title, "Open", "new", None))
    record(session, ticket, user.id, "jira_linked", {"key": key, "created": True}, internal=True)
    await session.commit()


async def link_issue(
    session: AsyncSession, ticket: Ticket, user: CurrentUser, client: JiraClient | None, raw: str
) -> None:
    jira = _require(client, user)
    key = normalize_key(raw)
    if key is None:
        raise TicketError(422, "that isn't a Jira key like OPS-123", {"fields": {"key": "invalid"}})
    try:
        issue = await jira.get_issue(key)
    except JiraError as exc:
        raise TicketError(502, str(exc)) from exc
    if issue is None:
        raise TicketError(422, f"{key} doesn't exist in Jira", {"fields": {"key": "not found"}})
    _store(ticket, issue)
    record(session, ticket, user.id, "jira_linked", {"key": key, "created": False}, internal=True)
    await session.commit()


async def unlink_issue(
    session: AsyncSession, ticket: Ticket, user: CurrentUser, client: JiraClient | None
) -> None:
    if not is_team(user):
        raise TicketError(403, "only the DevOps team can unlink Jira issues")
    if not ticket.jira_key:
        return
    record(session, ticket, user.id, "jira_unlinked", {"key": ticket.jira_key}, internal=True)
    ticket.jira_key = ticket.jira_status = ticket.jira_status_category = None
    ticket.jira_assignee = None
    ticket.jira_synced_at = None
    await session.commit()


async def refresh(session: AsyncSession, ticket: Ticket, client: JiraClient) -> bool:
    """Pull the issue's status. Records a timeline event when it changed. Caller commits."""
    if not ticket.jira_key:
        return False
    issue = await client.get_issue(ticket.jira_key)
    if issue is None:
        ticket.jira_synced_at = datetime.now(UTC)
        return False
    changed = issue.status != ticket.jira_status
    if changed:
        record(
            session,
            ticket,
            None,
            "jira_status_changed",
            {"key": issue.key, "from": ticket.jira_status, "to": issue.status},
            internal=True,
        )
    _store(ticket, issue)
    return changed
