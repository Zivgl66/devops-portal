"""Draft knowledge-base summaries for tickets resolved before the assistant existed.

    cd api && uv run python -m scripts.kb_backfill --limit 50            # drafts to review
    docker compose exec api python -m scripts.kb_backfill --approve       # trust the drafts

New resolutions are drafted by the worker; this is for history. Each resolved or closed ticket
with a root cause and no summary yet gets one drafted by the model. Without --approve the drafts
wait for a Contributor to review them on the ticket page; with --approve they go straight into
the knowledge base, shareable, and get embedded (fine for demo data or a history you trust).
Every call is logged in llm_usage like any other.
"""

import argparse
import asyncio
import sys

from sqlalchemy import func, select

from app.config import get_settings
from app.connectors.runtime import Runtime
from app.db import make_engine, make_sessionmaker
from app.llm.client import EmbeddingError
from app.models import KbEntry, Ticket
from app.services.assistant import AssistantError


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--limit", type=int, default=0, help="at most this many tickets (0 = all)")
    parser.add_argument("--approve", action="store_true", help="approve the drafts as shareable")
    args = parser.parse_args()

    settings = get_settings()
    engine = make_engine(settings.database_url)
    sessions = make_sessionmaker(engine)

    async with sessions() as session:
        assistant = await Runtime(settings).get_assistant(session)  # the llm connector
        if not assistant.available:
            print("No llm connector is configured (Admin > Connectors); nothing to do.")
            await engine.dispose()
            return 1
        query = (
            select(Ticket.id)
            .outerjoin(KbEntry, KbEntry.ticket_id == Ticket.id)
            .where(
                Ticket.status.in_(("resolved", "closed")),
                func.length(func.coalesce(Ticket.root_cause, "")) > 0,
                KbEntry.id.is_(None),
            )
            .order_by(Ticket.resolved_at)
        )
        if args.limit:
            query = query.limit(args.limit)
        ids = list(await session.scalars(query))
    print(f"{len(ids)} tickets to summarise")

    drafted = failed = 0
    approved: list = []
    for i, ticket_id in enumerate(ids, 1):
        async with sessions() as session:
            entry = KbEntry(ticket_id=ticket_id, status="pending")
            session.add(entry)
            await session.flush()
            entry = await session.scalar(select(KbEntry).where(KbEntry.id == entry.id))
            assert entry is not None
            try:
                await assistant.draft_entry(session, entry)
            except AssistantError as exc:
                failed += 1
                print(f"  ticket {ticket_id}: {exc.message}")
                await session.rollback()
                continue
            if args.approve:
                entry.status = "approved"
                entry.shareable = True
                approved.append(entry.id)
            await session.commit()
            drafted += 1
        if i % 25 == 0:
            print(f"  {i}/{len(ids)}")

    embedded = 0
    if approved and assistant.embedder is not None:
        async with sessions() as session:
            for start in range(0, len(approved), 50):
                batch = list(
                    (
                        await session.scalars(
                            select(KbEntry).where(KbEntry.id.in_(approved[start : start + 50]))
                        )
                    ).unique()
                )
                try:
                    embedded += await assistant.embed_entries(session, batch)
                except EmbeddingError as exc:
                    print(f"embedding failed ({exc}); the worker will retry")
                    break
            await session.commit()
        await assistant.embedder.aclose()
    await engine.dispose()
    state = "approved" if args.approve else "drafts to review"
    print(f"drafted {drafted} ({state}), failed {failed}, embedded {embedded}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
