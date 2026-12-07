"""The AI assistant: known-fix suggestions in the request form, the chat widget, and the
knowledge-base review on resolved tickets. Logic lives in app/services/assistant.py."""

import contextlib
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.auth.deps import ContributorDep, CurrentUser, CurrentUserDep, SessionDep
from app.llm.client import EmbeddingError
from app.models import (
    AiSuggestion,
    ChatMessage,
    ChatSession,
    KbEntry,
    TicketType,
)
from app.schemas import UserRef
from app.services import tickets as ticket_svc
from app.services.assistant import CHAT_SYSTEM, Assistant, AssistantError, Hit

router = APIRouter(prefix="/api", tags=["assistant"])


async def _assistant(request: Request, session: SessionDep) -> Assistant:
    return await request.app.state.runtime.get_assistant(session)


def _http(exc: AssistantError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


class Status(BaseModel):
    chat: bool
    suggestions: bool


@router.get("/assistant/status")
async def status(request: Request, _: CurrentUserDep, session: SessionDep) -> Status:
    a = await _assistant(request, session)
    enabled = a.settings.assistant_enabled
    return Status(chat=enabled and a.available, suggestions=enabled)


# --- known fixes in the request form ---------------------------------------------------------


class KnownFix(BaseModel):
    id: uuid.UUID
    title: str
    problem: str
    cause: str
    fix: str
    score: float
    ticket_key: str | None = None  # the DevOps team can open the source ticket


def _known(hit: Hit, user: CurrentUser, prefix: str) -> KnownFix:
    e = hit.entry
    return KnownFix(
        id=e.id,
        title=e.title,
        problem=e.problem,
        cause=e.cause,
        fix=e.fix,
        score=hit.score,
        ticket_key=ticket_svc.ticket_key(prefix, e.ticket.number)
        if ticket_svc.is_team(user) and e.ticket is not None
        else None,
    )  # fmt: skip


class SuggestIn(BaseModel):
    title: str = Field(max_length=200)
    description: str = Field("", max_length=20_000)
    type: str | None = Field(None, max_length=40)


class SuggestOut(BaseModel):
    suggestion_id: int | None
    items: list[KnownFix]


@router.post("/assistant/suggest")
async def suggest(
    body: SuggestIn, request: Request, user: CurrentUserDep, session: SessionDep
) -> SuggestOut:
    a = await _assistant(request, session)
    query = f"{body.title}\n{body.description}".strip()
    if not a.settings.assistant_enabled or len(query) < 8:
        return SuggestOut(suggestion_id=None, items=[])
    try:
        await a.check_rate(session, user.id)
    except AssistantError as exc:
        raise _http(exc) from exc
    hits = await a.search(session, query, include_private=ticket_svc.is_team(user))
    a.log(session, user.id, "suggest", a.embedder.model if a.embedder else "full-text")
    suggestion_id = None
    if hits:
        row = AiSuggestion(
            user_id=user.id,
            query=query[:4000],
            type_key=body.type,
            entry_ids=[str(h.entry.id) for h in hits],
        )
        session.add(row)
        await session.flush()
        suggestion_id = row.id
    await session.commit()
    prefix = request.app.state.settings.ticket_prefix
    return SuggestOut(suggestion_id=suggestion_id, items=[_known(h, user, prefix) for h in hits])


class OutcomeIn(BaseModel):
    outcome: Literal["solved", "escalated"]
    entry_id: uuid.UUID | None = None


@router.post("/assistant/suggestions/{suggestion_id}/outcome", status_code=204)
async def suggestion_outcome(
    suggestion_id: int, body: OutcomeIn, user: CurrentUserDep, session: SessionDep
) -> None:
    """ "This solved it" (a deflection: no ticket is filed) or "I still need help"."""
    row = await session.get(AiSuggestion, suggestion_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "suggestion not found")
    if row.ticket_id is not None:
        raise HTTPException(409, "a ticket was already opened for this")
    row.outcome = body.outcome
    row.decided_at = datetime.now(UTC)
    if body.outcome == "solved":
        if body.entry_id is not None and str(body.entry_id) not in row.entry_ids:
            raise HTTPException(422, "that fix wasn't one of the suggestions")
        row.solved_entry_id = body.entry_id
    await session.commit()


# --- chat ------------------------------------------------------------------------------------


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: uuid.UUID | None = None


class ChatMessageOut(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    content: str
    rating: Literal["up", "down"] | None
    sources: list[KnownFix]
    created_at: datetime


class ChatSessionOut(BaseModel):
    id: uuid.UUID
    title: str
    messages: list[ChatMessageOut]


async def _own_chat(session: SessionDep, chat_id: uuid.UUID, user: CurrentUser) -> ChatSession:
    chat = await session.get(ChatSession, chat_id)
    if chat is None or chat.user_id != user.id:
        raise HTTPException(404, "chat not found")
    return chat


def _sse(payload: dict) -> bytes:
    return f"data: {json.dumps(payload, default=str)}\n\n".encode()


@router.post("/assistant/chat")
async def chat(
    body: ChatIn, request: Request, user: CurrentUserDep, session: SessionDep
) -> StreamingResponse:
    """Streams the answer as server-sent events: session, sources, delta*, [replace], done."""
    a = await _assistant(request, session)
    if not (a.settings.assistant_enabled and a.available):
        raise HTTPException(503, "The assistant isn't available right now.")
    try:
        await a.check_rate(session, user.id)
    except AssistantError as exc:
        raise _http(exc) from exc

    if body.session_id is not None:
        conv = await _own_chat(session, body.session_id, user)
    else:
        conv = ChatSession(user_id=user.id, title=body.message.strip()[:120])
        session.add(conv)
        await session.flush()
    earlier = (
        await session.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == conv.id)
            .order_by(ChatMessage.id.desc())
            .limit(10)
        )
    ).all()
    history = [(m.role, m.content) for m in reversed(earlier)]
    asked = [c for r, c in history if r == "user"][-2:] + [body.message]
    hits = await a.search(session, "\n".join(asked), include_private=ticket_svc.is_team(user))
    session.add(ChatMessage(session_id=conv.id, role="user", content=body.message))
    conv.updated_at = datetime.now(UTC)
    await session.commit()

    prefix = request.app.state.settings.ticket_prefix
    sources = [_known(h, user, prefix).model_dump(mode="json") for h in hits]
    messages = a.chat_messages(history, hits, body.message)
    conv_id = conv.id
    sessions = request.app.state.sessionmaker

    async def events() -> AsyncIterator[bytes]:
        yield _sse({"type": "session", "session_id": str(conv_id)})
        yield _sse({"type": "sources", "sources": sources})
        async with sessions() as db:
            answer = ""
            try:
                async for kind, piece in a.stream(
                    db, feature="chat", user_id=user.id, system=CHAT_SYSTEM,
                    messages=messages,
                ):  # fmt: skip
                    if kind == "delta":
                        yield _sse({"type": "delta", "text": piece})
                    elif kind == "replace":
                        yield _sse({"type": "replace", "text": piece})
                    else:
                        answer = piece
            except AssistantError as exc:
                await db.commit()  # keep the usage log
                yield _sse({"type": "error", "message": exc.message})
                return
            row = ChatMessage(
                session_id=conv_id,
                role="assistant",
                content=answer,
                entry_ids=[s["id"] for s in sources],
            )
            db.add(row)
            await db.commit()
            yield _sse({"type": "done", "message_id": row.id})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/assistant/chat/{chat_id}")
async def get_chat(
    chat_id: uuid.UUID, request: Request, user: CurrentUserDep, session: SessionDep
) -> ChatSessionOut:
    conv = await _own_chat(session, chat_id, user)
    rows = (
        await session.scalars(
            select(ChatMessage).where(ChatMessage.session_id == conv.id).order_by(ChatMessage.id)
        )
    ).all()
    ids = {uuid.UUID(i) for m in rows for i in m.entry_ids}
    entries = {
        e.id: e
        for e in (await session.scalars(select(KbEntry).where(KbEntry.id.in_(ids)))).unique()
    }
    prefix = request.app.state.settings.ticket_prefix
    team = ticket_svc.is_team(user)

    def sources(m: ChatMessage) -> list[KnownFix]:
        found = [entries.get(uuid.UUID(i)) for i in m.entry_ids]
        return [
            _known(Hit(e, 0.0), user, prefix)
            for e in found
            if e is not None and e.status == "approved" and (team or e.shareable)
        ]

    return ChatSessionOut(
        id=conv.id,
        title=conv.title,
        messages=[
            ChatMessageOut(
                id=m.id,
                role=m.role,  # type: ignore[arg-type]
                content=m.content,
                rating=m.rating,  # type: ignore[arg-type]
                sources=sources(m),
                created_at=m.created_at,
            )
            for m in rows
        ],
    )


class RatingIn(BaseModel):
    rating: Literal["up", "down"] | None


@router.post("/assistant/chat/messages/{message_id}/rating", status_code=204)
async def rate_message(
    message_id: int, body: RatingIn, user: CurrentUserDep, session: SessionDep
) -> None:
    msg = await session.get(ChatMessage, message_id)
    if msg is None or msg.role != "assistant":
        raise HTTPException(404, "message not found")
    await _own_chat(session, msg.session_id, user)
    msg.rating = body.rating
    await session.commit()


class TicketDraft(BaseModel):
    type: str
    title: str
    description: str
    priority: Literal["P1", "P2", "P3", "P4"]


@router.post("/assistant/chat/{chat_id}/ticket-draft")
async def ticket_draft(
    chat_id: uuid.UUID, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDraft:
    """Turn the conversation into a prefilled request (nothing is filed until they submit)."""
    a = await _assistant(request, session)
    conv = await _own_chat(session, chat_id, user)
    rows = (
        await session.scalars(
            select(ChatMessage).where(ChatMessage.session_id == conv.id).order_by(ChatMessage.id)
        )
    ).all()
    if not rows:
        raise HTTPException(422, "the chat is empty")
    types = await session.scalars(
        select(TicketType).where(TicketType.is_active).order_by(TicketType.sort_order)
    )
    try:
        draft = await a.draft_ticket(
            session, user.id, [(m.role, m.content) for m in rows],
            [(t.key, t.name) for t in types],
        )  # fmt: skip
    except AssistantError as exc:
        await session.commit()
        raise _http(exc) from exc
    await session.commit()
    return TicketDraft(**draft)


# --- knowledge-base review on a resolved ticket (DevOps team) ---------------------------------


class KbOut(BaseModel):
    status: Literal["none", "pending", "draft", "approved", "failed"]
    title: str = ""
    problem: str = ""
    cause: str = ""
    fix: str = ""
    shareable: bool = True
    last_error: str | None = None
    reviewed_by: UserRef | None = None
    reviewed_at: datetime | None = None
    assistant_configured: bool


async def _kb(session: SessionDep, number: int, user: CurrentUser) -> tuple:
    try:
        ticket = await ticket_svc.get_visible_ticket(session, number, user)
    except ticket_svc.TicketError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    entry = await session.scalar(select(KbEntry).where(KbEntry.ticket_id == ticket.id))
    return ticket, entry


def _kb_out(entry: KbEntry | None, configured: bool) -> KbOut:
    if entry is None:
        return KbOut(status="none", assistant_configured=configured)
    return KbOut(
        status=entry.status,  # type: ignore[arg-type]
        title=entry.title,
        problem=entry.problem,
        cause=entry.cause,
        fix=entry.fix,
        shareable=entry.shareable,
        last_error=entry.last_error,
        reviewed_by=UserRef.of(entry.reviewed_by),
        reviewed_at=entry.reviewed_at,
        assistant_configured=configured,
    )


def _number(key: str) -> int:
    number = ticket_svc.parse_ticket_ref(key)
    if number is None:
        raise HTTPException(404, "ticket not found")
    return number


@router.get("/tickets/{key}/kb")
async def get_kb(key: str, request: Request, user: ContributorDep, session: SessionDep) -> KbOut:
    _, entry = await _kb(session, _number(key), user)
    return _kb_out(entry, (await _assistant(request, session)).available)


class KbIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    problem: str = Field(min_length=3, max_length=8000)
    cause: str = Field("", max_length=8000)
    fix: str = Field(min_length=3, max_length=8000)
    shareable: bool = True
    approve: bool = True


@router.put("/tickets/{key}/kb")
async def save_kb(
    key: str, body: KbIn, request: Request, user: ContributorDep, session: SessionDep
) -> KbOut:
    """Edit the summary and approve it (it then reaches the assistant) or keep it as a draft."""
    a = await _assistant(request, session)
    ticket, entry = await _kb(session, _number(key), user)
    if ticket.status not in ("resolved", "closed"):
        raise HTTPException(409, "only resolved tickets go into the knowledge base")
    if entry is None:
        entry = KbEntry(ticket_id=ticket.id, status="draft")
        session.add(entry)
    entry.title, entry.problem = body.title.strip(), body.problem.strip()
    entry.cause, entry.fix = body.cause.strip(), body.fix.strip()
    entry.shareable = body.shareable
    entry.status = "approved" if body.approve else "draft"
    entry.last_error = None
    entry.reviewed_by_id = user.id
    entry.reviewed_at = datetime.now(UTC)
    entry.embedding = None  # the text changed; the worker re-embeds if this call can't
    entry.embedding_model = None
    await session.flush()
    if entry.status == "approved":
        with contextlib.suppress(EmbeddingError):  # the worker retries
            await a.embed_entries(session, [entry])
    await session.commit()
    entry = await session.scalar(
        select(KbEntry).where(KbEntry.id == entry.id).execution_options(populate_existing=True)
    )
    return _kb_out(entry, a.available)


@router.post("/tickets/{key}/kb/redraft")
async def redraft_kb(
    key: str, request: Request, user: ContributorDep, session: SessionDep
) -> KbOut:
    """Ask the worker for a fresh draft (also for tickets resolved before the assistant)."""
    ticket, entry = await _kb(session, _number(key), user)
    if ticket.status not in ("resolved", "closed"):
        raise HTTPException(409, "only resolved tickets go into the knowledge base")
    if entry is None:
        entry = KbEntry(ticket_id=ticket.id, status="pending")
        session.add(entry)
    else:
        entry.status, entry.attempts, entry.last_error = "pending", 0, None
    await session.commit()
    return _kb_out(entry, (await _assistant(request, session)).available)
