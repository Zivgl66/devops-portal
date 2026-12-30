"""SLA timers on a 24/7 clock.

Each ticket has two clocks, both started when the ticket is opened:
  response    stops at the team's first visible move (first_response_at)
  resolution  stops when the ticket is resolved (resolved_at)
Both pause while the ticket is "waiting on requester". Due dates are stored on the ticket so they
can be queried; pausing shifts them, and a priority change recomputes them.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import SlaPolicy, Ticket

WARN_AT = 0.75  # warn when 75% of the time is used

ClockState = Literal["ok", "warning", "breached", "paused", "met", "missed", "stopped"]
OPEN = ("new", "triaged", "in_progress", "waiting_on_user")


async def apply_policy(session: AsyncSession, ticket: Ticket) -> None:
    """(Re)compute both due dates from the policy for the ticket's priority."""
    policy = await session.get(SlaPolicy, ticket.priority)
    if policy is None:
        ticket.response_due_at = ticket.resolution_due_at = None
        return
    shift = timedelta(seconds=ticket.sla_paused_seconds)
    ticket.response_due_at = ticket.created_at + timedelta(minutes=policy.response_minutes) + shift
    ticket.resolution_due_at = (
        ticket.created_at + timedelta(minutes=policy.resolution_minutes) + shift
    )
    # a new deadline gets its own warning and breach alerts
    ticket.response_warned_at = ticket.response_breached_at = None
    ticket.resolution_warned_at = ticket.resolution_breached_at = None


def pause(ticket: Ticket, now: datetime) -> None:
    if ticket.sla_paused_at is None:
        ticket.sla_paused_at = now


def resume(ticket: Ticket, now: datetime) -> None:
    if ticket.sla_paused_at is None:
        return
    delta = now - ticket.sla_paused_at
    ticket.sla_paused_seconds += int(delta.total_seconds())
    if ticket.response_due_at:
        ticket.response_due_at += delta
    if ticket.resolution_due_at:
        ticket.resolution_due_at += delta
    ticket.sla_paused_at = None


@dataclass
class Clock:
    state: ClockState
    due_at: datetime | None
    warn_at: datetime | None


def _warn_at(ticket: Ticket, due: datetime) -> datetime:
    target = due - ticket.created_at - timedelta(seconds=ticket.sla_paused_seconds)
    return due - target * (1 - WARN_AT)


def clock(ticket: Ticket, which: Literal["response", "resolution"], now: datetime) -> Clock | None:
    due = ticket.response_due_at if which == "response" else ticket.resolution_due_at
    if due is None:
        return None
    done = ticket.first_response_at if which == "response" else ticket.resolved_at
    warn = _warn_at(ticket, due)
    if done is not None:
        return Clock("met" if done <= due else "missed", due, warn)
    if ticket.status not in OPEN:
        return Clock("stopped", due, warn)  # rejected, duplicate or withdrawn: not counted
    if ticket.sla_paused_at is not None:
        return Clock("paused", due, warn)
    if now >= due:
        return Clock("breached", due, warn)
    if now >= warn:
        return Clock("warning", due, warn)
    return Clock("ok", due, warn)


def headline(ticket: Ticket, now: datetime) -> tuple[str, Clock] | None:
    """The clock that matters most right now: response until it's met, then resolution."""
    response = clock(ticket, "response", now)
    if response and response.state in ("ok", "warning", "breached", "paused"):
        return "response", response
    resolution = clock(ticket, "resolution", now)
    return ("resolution", resolution) if resolution else None
