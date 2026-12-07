"""agent actions: changes the diagnosis agent proposes (PRs, Jenkins triggers) and their approval

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_actions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("number", sa.Integer(), nullable=False),  # 1, 2... within the run
        sa.Column(
            "run_id", sa.Uuid(), sa.ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "ticket_id", sa.Uuid(), sa.ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("connector", sa.String(63), nullable=False),
        sa.Column("connector_type", sa.String(40), nullable=False),
        sa.Column("tool", sa.String(80), nullable=False),
        sa.Column("target", sa.String(300), nullable=False),  # repo / job, for people
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),  # the validated input it will execute
        # proposed | approved | rejected | running | done | failed | undone | expired
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("approval_mode", sa.String(20), nullable=False),  # required | auto
        sa.Column("result", JSONB()),  # links and ids (pr_url, branch, queue_url...)
        sa.Column("error", sa.Text()),
        sa.Column("decided_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("undone_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("undone_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_agent_actions_run", "agent_actions", ["run_id", "number"], unique=True)
    op.create_index("ix_agent_actions_ticket", "agent_actions", ["ticket_id"])
    op.create_index("ix_agent_actions_created", "agent_actions", ["created_at"])


def downgrade() -> None:
    op.drop_table("agent_actions")
