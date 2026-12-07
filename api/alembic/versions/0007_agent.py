"""diagnosis agent: runs and their steps, service infra mappings, auto-run per type, app settings

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=None if nullable else sa.text("now()"),
    )


def upgrade() -> None:
    # where each service lives, per connector type, e.g.
    # {"kubernetes": {"connector": "kubernetes", "namespace": "payments", "deployment": "api"}}
    op.add_column("services", sa.Column("infra", JSONB(), nullable=False, server_default="{}"))
    op.add_column(
        "ticket_types",
        sa.Column("agent_auto_run", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(80), primary_key=True),
        sa.Column("value", JSONB(), nullable=False),
        sa.Column("updated_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        _ts("updated_at"),
    )

    op.create_table(
        "agent_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "ticket_id",
            sa.Uuid(),
            sa.ForeignKey("tickets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # queued | running | cancelling | succeeded | failed | cancelled
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("trigger", sa.String(20), nullable=False),  # manual | auto
        sa.Column("requested_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("model", sa.String(120)),
        sa.Column("result", sa.Text()),  # the diagnosis (markdown), also posted as an internal note
        sa.Column("error", sa.Text()),
        sa.Column("tool_calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rating", sa.String(10)),  # up | down
        sa.Column("rated_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "shared_comment_id", sa.Uuid(), sa.ForeignKey("comments.id", ondelete="SET NULL")
        ),
        _ts("created_at"),
        _ts("started_at", nullable=True),
        _ts("finished_at", nullable=True),
    )
    op.create_index("ix_agent_runs_ticket_id", "agent_runs", ["ticket_id"])
    op.create_index("ix_agent_runs_status", "agent_runs", ["status"])
    # one active run per ticket
    op.execute(
        "CREATE UNIQUE INDEX uq_agent_runs_active ON agent_runs (ticket_id) "
        "WHERE status IN ('queued', 'running', 'cancelling')"
    )

    op.create_table(
        "agent_steps",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "run_id", sa.Uuid(), sa.ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),  # thought | tool_call | final | error
        sa.Column("tool", sa.String(80)),
        sa.Column("input", JSONB()),
        sa.Column("output", sa.Text()),  # redacted and truncated, exactly what the model saw
        sa.Column("is_error", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("duration_ms", sa.Integer()),
        _ts("created_at"),
    )
    op.create_index("ix_agent_steps_run_seq", "agent_steps", ["run_id", "seq"])


def downgrade() -> None:
    op.drop_table("agent_steps")
    op.drop_table("agent_runs")
    op.drop_table("app_settings")
    op.drop_column("ticket_types", "agent_auto_run")
    op.drop_column("services", "infra")
