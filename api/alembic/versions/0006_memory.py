"""knowledge base -> memory: entries from more sources than tickets, embedding dimension

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-07

HNSW indexes are not created here: their dimension depends on the embedding model, which is a
connector setting. The worker creates one per (model, dimension) when it embeds
(app/services/assistant.py: ensure_vector_index).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ticket_fix (a resolved ticket's summary) | manual | runbook | doc | service_note
    op.add_column(
        "kb_entries",
        sa.Column("source", sa.String(20), nullable=False, server_default="ticket_fix"),
    )
    op.add_column("kb_entries", sa.Column("embedding_dim", sa.Integer()))
    op.add_column(
        "kb_entries",
        sa.Column("created_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
    )
    op.alter_column("kb_entries", "ticket_id", nullable=True)
    op.execute(
        "UPDATE kb_entries SET embedding_dim = vector_dims(embedding) WHERE embedding IS NOT NULL"
    )
    op.create_index("ix_kb_entries_source", "kb_entries", ["source"])


def downgrade() -> None:
    op.execute("DELETE FROM kb_entries WHERE ticket_id IS NULL")
    op.drop_index("ix_kb_entries_source", "kb_entries")
    op.alter_column("kb_entries", "ticket_id", nullable=False)
    op.drop_column("kb_entries", "created_by_id")
    op.drop_column("kb_entries", "embedding_dim")
    op.drop_column("kb_entries", "source")
