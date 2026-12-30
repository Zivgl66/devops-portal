"""Background jobs: send queued email, watch SLA clocks, sync Jira, auto-close resolved tickets,
draft and embed knowledge-base summaries. (The diagnosis agent runs in its own container:
`python -m app.agent`.)

By default they run as a loop inside the api process (background_jobs=inprocess); with
background_jobs=separate, run them with `python -m app.worker`. Several processes can run them
at once: email rows are claimed with FOR UPDATE SKIP LOCKED, and the other jobs take a Postgres
advisory lock so only one runs each pass.
"""

import asyncio
import contextlib
import logging
import signal
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.connectors.runtime import Runtime
from app.db import make_engine, make_sessionmaker
from app.llm.client import EmbeddingError
from app.models import EmailOutbox, KbEntry, Ticket
from app.services import jira_tickets, sla
from app.services.assistant import Assistant, AssistantError
from app.services.emails import Mailer, make_mailer
from app.services.jira import JiraClient, JiraError, make_jira
from app.services.notify import (
    EMAIL_FAILING,
    admins,
    key_of,
    notify,
    team_members,
    tell_admins,
)
from app.services.tickets import OPEN_STATUSES, record

log = logging.getLogger("devops_portal.worker")

MAX_ATTEMPTS = 6
# A failed email is tried again after 2, 4, 8, 16 and 32 minutes and then every hour, for three
# days in all: a mail outage over a weekend loses nothing.
EMAIL_ATTEMPTS = 77
EMAIL_ALERT_AFTER = 5  # failures of one email (half an hour): tell the admins
EMAIL_FAILURES_PER_PASS = 3  # in a row: the mail server is down, so don't wait for it 50 times
LOCK_SLA = 0x5_1A
LOCK_JIRA = 0x7_12A
LOCK_CLOSE = 0xC_105E
KB_BATCH = 5
EMBED_BATCH = 50


async def _try_lock(session: AsyncSession, key: int) -> bool:
    """A transaction-scoped advisory lock: released on commit/rollback."""
    return bool(await session.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": key}))


# --- email -------------------------------------------------------------------------------------


async def deliver_emails(
    session: AsyncSession, mailer: Mailer, now: datetime, batch: int = 50
) -> int:
    rows = (
        await session.scalars(
            select(EmailOutbox)
            .where(
                EmailOutbox.sent_at.is_(None),
                EmailOutbox.attempts < EMAIL_ATTEMPTS,
                EmailOutbox.next_attempt_at <= now,
            )
            .order_by(EmailOutbox.id)
            .limit(batch)
            .with_for_update(skip_locked=True)
        )
    ).all()
    stuck: EmailOutbox | None = None
    failures = 0
    sent = 0
    for email in rows:
        try:
            await mailer.send(email.to_address, email.subject, email.text_body, email.html_body)
        except Exception as exc:  # any failure: back off and retry later
            email.attempts += 1
            email.last_error = f"{type(exc).__name__}: {exc}"[:2000]
            email.next_attempt_at = now + timedelta(minutes=min(2**email.attempts, 60))
            log.warning("email %s to %s failed (attempt %s): %s", email.id, email.to_address,
                        email.attempts, exc)  # fmt: skip
            if email.attempts >= EMAIL_ALERT_AFTER:
                stuck = email
            failures += 1
            if failures == EMAIL_FAILURES_PER_PASS:
                break
        else:
            email.sent_at = now
            email.attempts += 1
            sent += 1
            failures = 0
    if stuck is not None:
        await tell_admins(
            session, kind=EMAIL_FAILING, now=now,
            title="Some email isn't being delivered",
            body=f"The one to {stuck.to_address} failed {stuck.attempts} times: "
            f"{stuck.last_error}",
        )  # fmt: skip
    await session.commit()
    return sent


# --- SLA ---------------------------------------------------------------------------------------


async def check_sla(session: AsyncSession, settings: Settings, now: datetime) -> int:
    """Warn at 75% of each clock and alert on breach, once per deadline."""
    if not await _try_lock(session, LOCK_SLA):
        return 0
    tickets = (
        (
            await session.scalars(
                select(Ticket).where(
                    Ticket.status.in_(OPEN_STATUSES),
                    Ticket.sla_paused_at.is_(None),
                    (Ticket.response_breached_at.is_(None) & Ticket.first_response_at.is_(None))
                    | (Ticket.resolution_breached_at.is_(None) & Ticket.resolved_at.is_(None)),
                )
            )
        )
        .unique()
        .all()
    )
    alerts = 0
    team = None
    for ticket in tickets:
        for which in ("response", "resolution"):
            c = sla.clock(ticket, which, now)  # type: ignore[arg-type]
            if c is None or c.state not in ("warning", "breached"):
                continue
            warned = f"{which}_warned_at"
            breached = f"{which}_breached_at"
            key = key_of(settings, ticket)
            target = "a first response" if which == "response" else "a resolution"
            if c.state == "breached" and getattr(ticket, breached) is None:
                setattr(ticket, breached, now)
                setattr(ticket, warned, getattr(ticket, warned) or now)
                if team is None:
                    team = await team_members(session)
                people = [ticket.assignee] if ticket.assignee else team
                record(
                    session,
                    ticket,
                    None,
                    "sla_breached",
                    {"clock": which},
                    internal=True,
                    touch=False,
                )
                await notify(
                    session, settings, [*people, *(await admins(session))], ticket=ticket,
                    kind="sla_breach",
                    title=f"SLA breached: {key} missed its {which} target",
                    body=f"{ticket.title}\n\nPriority {ticket.priority}. {target.capitalize()} "
                    f"was due {c.due_at:%Y-%m-%d %H:%M} UTC.",
                )  # fmt: skip
                alerts += 1
            elif c.state == "warning" and getattr(ticket, warned) is None:
                setattr(ticket, warned, now)
                if team is None:
                    team = await team_members(session)
                await notify(
                    session, settings, [ticket.assignee] if ticket.assignee else team,
                    ticket=ticket, kind="sla_warning",
                    title=f"SLA warning: {key} needs {target} by {c.due_at:%H:%M} UTC",
                    body=f"{ticket.title}\n\nPriority {ticket.priority}. 75% of the time is used.",
                )  # fmt: skip
                alerts += 1
    await session.commit()
    return alerts


# --- Jira --------------------------------------------------------------------------------------


async def sync_jira(
    session: AsyncSession, settings: Settings, client: JiraClient, now: datetime, batch: int = 50
) -> int:
    if not await _try_lock(session, LOCK_JIRA):
        return 0
    due = now - timedelta(minutes=settings.jira_sync_minutes)
    recent = now - timedelta(days=7)
    tickets = (
        (
            await session.scalars(
                select(Ticket)
                .where(
                    Ticket.jira_key.is_not(None),
                    Ticket.status.in_(OPEN_STATUSES) | (Ticket.updated_at >= recent),
                    Ticket.jira_synced_at.is_(None) | (Ticket.jira_synced_at <= due),
                )
                .order_by(Ticket.jira_synced_at.nulls_first())
                .limit(batch)
            )
        )
        .unique()
        .all()
    )
    changed = 0
    for ticket in tickets:
        try:
            if await jira_tickets.refresh(session, ticket, client):
                changed += 1
        except JiraError as exc:
            log.warning("Jira sync of %s failed: %s", ticket.jira_key, exc)
            ticket.jira_synced_at = now  # try again next period, not every pass
    await session.commit()
    return changed


# --- auto-close ---------------------------------------------------------------------------------


async def auto_close(session: AsyncSession, settings: Settings, now: datetime) -> int:
    if settings.auto_close_days <= 0 or not await _try_lock(session, LOCK_CLOSE):
        return 0
    cutoff = now - timedelta(days=settings.auto_close_days)
    tickets = (
        (
            await session.scalars(
                select(Ticket).where(Ticket.status == "resolved", Ticket.resolved_at <= cutoff)
            )
        )
        .unique()
        .all()
    )
    for ticket in tickets:
        ticket.status = "closed"
        ticket.closed_at = now
        record(session, ticket, None, "status_changed",
               {"from": "resolved", "to": "closed", "auto": "no reply"})  # fmt: skip
        await notify(
            session, settings, [ticket.requester], ticket=ticket, kind="status",
            title=f"{key_of(settings, ticket)} was closed",
            body=f"{ticket.title}\n\nIt was resolved {settings.auto_close_days} days ago and "
            "nobody reopened it. Reply on the ticket if you still need help.",
        )  # fmt: skip
    await session.commit()
    return len(tickets)


# --- knowledge base ----------------------------------------------------------------------------


async def draft_kb(session: AsyncSession, settings: Settings, assistant: Assistant) -> int:
    """Draft a summary for each newly resolved ticket and ask its assignee to review it."""
    if not assistant.available:
        return 0
    entries = (
        (
            await session.scalars(
                select(KbEntry)
                .where(KbEntry.status == "pending")
                .order_by(KbEntry.created_at)
                .limit(KB_BATCH)
                .with_for_update(skip_locked=True, of=KbEntry)
            )
        )
        .unique()
        .all()
    )
    done = 0
    for entry in entries:
        try:
            await assistant.draft_entry(session, entry)
        except AssistantError as exc:
            entry.attempts += 1
            entry.last_error = exc.message
            if entry.attempts >= MAX_ATTEMPTS:
                entry.status = "failed"
            continue
        done += 1
        ticket = entry.ticket
        if ticket is None:
            continue
        await notify(
            session, settings, [ticket.assignee], ticket=ticket, kind="kb_draft",
            title=f"Review the knowledge-base summary for {key_of(settings, ticket)}",
            body=f"{entry.title}\n\nApprove it on the ticket so the assistant can suggest the fix "
            "to people with the same problem.",
        )  # fmt: skip
    await session.commit()
    return done


async def embed_kb(session: AsyncSession, assistant: Assistant) -> int:
    """Embed approved entries that have no vector yet, or one from another embedding model."""
    if assistant.embedder is None:
        return 0
    entries = (
        (
            await session.scalars(
                select(KbEntry)
                .where(assistant.needs_embedding())
                .limit(EMBED_BATCH)
                .with_for_update(skip_locked=True, of=KbEntry)
            )
        )
        .unique()
        .all()
    )
    try:
        done = await assistant.embed_entries(session, list(entries))
    except EmbeddingError:
        await session.rollback()
        raise
    await session.commit()
    return done


# --- loop --------------------------------------------------------------------------------------


async def run_once(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    mailer: Mailer,
    jira: JiraClient | None,
    runtime: Runtime | None = None,
) -> None:
    now = datetime.now(UTC)
    assistant: Assistant | None = None
    if runtime is not None:
        async with sessions() as session:
            assistant = await runtime.get_assistant(session)
    jobs = [
        ("email", lambda s: deliver_emails(s, mailer, now)),
        ("sla", lambda s: check_sla(s, settings, now)),
        ("auto-close", lambda s: auto_close(s, settings, now)),
    ]
    if assistant is not None:
        jobs.append(("kb-draft", lambda s: draft_kb(s, settings, assistant)))
        jobs.append(("kb-embed", lambda s: embed_kb(s, assistant)))
    if jira is not None:
        jobs.append(("jira", lambda s: sync_jira(s, settings, jira, now)))
    for name, job in jobs:
        async with sessions() as session:
            try:
                done = await job(session)
                if done:
                    log.info("%s: %s", name, done)
            except Exception:
                await session.rollback()
                log.exception("worker job %s failed", name)


async def jobs_loop(settings: Settings, stop: asyncio.Event, runtime: Runtime) -> None:
    """Run the jobs every `worker_interval_seconds` until `stop` is set. Used by
    `python -m app.worker` and, with background_jobs=inprocess, as a task inside the api."""
    engine = make_engine(settings, direct=True)  # advisory locks: no RDS Proxy
    sessions = make_sessionmaker(engine)
    mailer = make_mailer(settings)
    jira = make_jira(settings)
    log.info("background jobs started (email=%s, jira=%s, every %ss)", settings.email_backend,
             "on" if jira else "off", settings.worker_interval_seconds)  # fmt: skip
    try:
        while not stop.is_set():
            try:
                await run_once(sessions, settings, mailer, jira, runtime)
            except Exception:  # never let one bad pass end the loop (or the api)
                log.exception("background jobs pass failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), settings.worker_interval_seconds)
    finally:
        if jira is not None:
            await jira.aclose()
        await engine.dispose()
        log.info("background jobs stopped")


def stop_on_signals(stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # Windows
            loop.add_signal_handler(sig, stop.set)


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    settings = get_settings()
    runtime = Runtime(settings)  # LLM clients from the connectors, rebuilt on change
    stop = asyncio.Event()
    stop_on_signals(stop)
    try:
        await jobs_loop(settings, stop, runtime)
    finally:
        await runtime.aclose()


async def pending_emails(session: AsyncSession) -> int:
    return (
        await session.scalar(
            select(func.count()).select_from(EmailOutbox).where(EmailOutbox.sent_at.is_(None))
        )
        or 0
    )


if __name__ == "__main__":
    asyncio.run(main())
