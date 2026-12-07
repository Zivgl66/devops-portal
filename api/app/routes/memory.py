"""Admin: the assistant's memory beyond ticket summaries (runbooks, docs, service notes, ...).

Entries added here are approved at once and embedded like approved ticket summaries; the chat
and the request-form lookup use them the same way."""

import contextlib
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.auth.deps import AdminDep, SessionDep
from app.llm.client import EmbeddingError
from app.models import KbEntry

router = APIRouter(prefix="/api/admin/memory", tags=["memory"])

ManualSource = Literal["manual", "runbook", "doc", "service_note"]


class MemoryOut(BaseModel):
    id: uuid.UUID
    source: str
    title: str
    content: str
    fix: str
    shareable: bool
    embedded: bool
    updated_at: datetime


class MemoryList(BaseModel):
    counts: dict[str, int]  # approved entries per source, ticket summaries included
    items: list[MemoryOut]  # the entries added here (not ticket summaries)


class MemoryIn(BaseModel):
    source: ManualSource = "manual"
    title: str = Field(min_length=3, max_length=200)
    content: str = Field(min_length=3, max_length=20_000)
    fix: str = Field("", max_length=8000)
    shareable: bool = False


def _out(e: KbEntry) -> MemoryOut:
    return MemoryOut(
        id=e.id,
        source=e.source,
        title=e.title,
        content=e.problem,
        fix=e.fix,
        shareable=e.shareable,
        embedded=e.embedding_model is not None,
        updated_at=e.updated_at,
    )


async def _list(session: SessionDep) -> MemoryList:
    counts = dict(
        (
            await session.execute(
                select(KbEntry.source, func.count())
                .where(KbEntry.status == "approved")
                .group_by(KbEntry.source)
            )
        ).all()
    )
    rows = await session.scalars(
        select(KbEntry).where(KbEntry.ticket_id.is_(None)).order_by(KbEntry.updated_at.desc())
    )
    return MemoryList(counts=counts, items=[_out(e) for e in rows.unique()])


@router.get("")
async def list_memory(_: AdminDep, session: SessionDep) -> MemoryList:
    return await _list(session)


async def _save(request: Request, session: SessionDep, entry: KbEntry, body: MemoryIn) -> None:
    entry.source, entry.title = body.source, body.title.strip()
    entry.problem, entry.fix, entry.cause = body.content.strip(), body.fix.strip(), ""
    entry.shareable, entry.status = body.shareable, "approved"
    entry.embedding = entry.embedding_model = entry.embedding_dim = None
    entry.updated_at = datetime.now(UTC)
    await session.flush()
    assistant = await request.app.state.runtime.get_assistant(session)
    with contextlib.suppress(EmbeddingError):  # the worker retries
        await assistant.embed_entries(session, [entry])
    await session.commit()


@router.post("", status_code=201)
async def add_memory(
    body: MemoryIn, request: Request, admin: AdminDep, session: SessionDep
) -> MemoryList:
    entry = KbEntry(created_by_id=admin.id, reviewed_by_id=admin.id, reviewed_at=datetime.now(UTC))
    session.add(entry)
    await _save(request, session, entry, body)
    return await _list(session)


async def _manual(session: SessionDep, entry_id: uuid.UUID) -> KbEntry:
    entry = await session.get(KbEntry, entry_id)
    if entry is None or entry.ticket_id is not None:
        raise HTTPException(404, "memory entry not found (ticket summaries live on their ticket)")
    return entry


@router.put("/{entry_id}")
async def update_memory(
    entry_id: uuid.UUID, body: MemoryIn, request: Request, _: AdminDep, session: SessionDep
) -> MemoryList:
    await _save(request, session, await _manual(session, entry_id), body)
    return await _list(session)


@router.delete("/{entry_id}")
async def delete_memory(entry_id: uuid.UUID, _: AdminDep, session: SessionDep) -> MemoryList:
    await session.delete(await _manual(session, entry_id))
    await session.commit()
    return await _list(session)
