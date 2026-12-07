"""AI assistant: knowledge base (pgvector), suggestions/deflections, chat, LLM usage

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=None if nullable else sa.text("now()"),
    )


PGVECTOR_HELP = (
    "The knowledge base needs the pgvector extension. On AWS RDS for PostgreSQL (15.2+ / 16) it is "
    "installed but must be enabled once by a user with the rds_superuser role: "
    "CREATE EXTENSION vector; (see docs/aws-setup.md). Then run the migrations again."
)


def _ensure_pgvector() -> None:
    """Enable pgvector, or stop with a message that says what to do (RDS needs rds_superuser)."""
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar():
        return
    available = bind.execute(
        sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")
    ).scalar()
    if not available:
        raise RuntimeError("pgvector isn't available on this Postgres server. " + PGVECTOR_HELP)
    try:
        bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    except sa.exc.DBAPIError as exc:
        raise RuntimeError(
            f"Couldn't create the pgvector extension ({exc.orig}). {PGVECTOR_HELP}"
        ) from exc


def upgrade() -> None:
    _ensure_pgvector()

    op.create_table(
        "kb_entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "ticket_id",
            sa.Uuid(),
            sa.ForeignKey("tickets.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        # pending (waiting for the worker's draft) | draft | approved | failed
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("title", sa.String(200), nullable=False, server_default=""),
        sa.Column("problem", sa.Text(), nullable=False, server_default=""),
        sa.Column("cause", sa.Text(), nullable=False, server_default=""),
        sa.Column("fix", sa.Text(), nullable=False, server_default=""),
        # only shareable entries reach people outside the DevOps team
        sa.Column("shareable", sa.Boolean(), nullable=False, server_default=sa.true()),
        # No fixed dimension: the embedding model is a setting. Rows are compared only with
        # vectors from the same model, and a model change re-embeds them (see app/worker.py).
        sa.Column("embedding", Vector()),
        sa.Column("embedding_model", sa.String(120)),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text()),
        sa.Column("reviewed_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        _ts("reviewed_at", nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_kb_entries_status", "kb_entries", ["status"])

    op.create_table(
        "ai_suggestions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("type_key", sa.String(40)),
        sa.Column("entry_ids", JSONB(), nullable=False, server_default="[]"),
        # shown | solved (a deflection) | escalated ("I still need help")
        sa.Column("outcome", sa.String(20), nullable=False, server_default="shown"),
        sa.Column(
            "solved_entry_id", sa.Uuid(), sa.ForeignKey("kb_entries.id", ondelete="SET NULL")
        ),
        sa.Column("ticket_id", sa.Uuid(), sa.ForeignKey("tickets.id", ondelete="SET NULL")),
        _ts("created_at"),
        _ts("decided_at", nullable=True),
    )
    op.create_index("ix_ai_suggestions_created_at", "ai_suggestions", ["created_at"])
    op.create_index("ix_ai_suggestions_user_id", "ai_suggestions", ["user_id"])

    op.create_table(
        "chat_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("title", sa.String(200), nullable=False, server_default=""),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_chat_sessions_user_id", "chat_sessions", ["user_id"])
    op.create_table(
        "chat_messages",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(20), nullable=False),  # user | assistant
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("entry_ids", JSONB(), nullable=False, server_default="[]"),
        sa.Column("rating", sa.String(10)),  # up | down
        _ts("created_at"),
    )
    op.create_index("ix_chat_messages_session_id", "chat_messages", ["session_id"])

    op.create_table(
        "llm_usage",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        # chat | suggest | kb_draft | ticket_draft | embed
        sa.Column("feature", sa.String(30), nullable=False),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stop_reason", sa.String(30)),
        sa.Column("ok", sa.Boolean(), nullable=False, server_default=sa.true()),
        _ts("created_at"),
    )
    op.create_index("ix_llm_usage_user_created", "llm_usage", ["user_id", "created_at"])
    op.create_index("ix_llm_usage_created_at", "llm_usage", ["created_at"])


def downgrade() -> None:
    for table in ("llm_usage", "chat_messages", "chat_sessions", "ai_suggestions", "kb_entries"):
        op.drop_table(table)
