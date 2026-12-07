"""notifications, email outbox, SLA policies and timers, Jira links

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Default targets (PLAN.md open question 3), in minutes, on a 24/7 clock.
SEED_SLA = [
    ("P1", 15, 4 * 60),
    ("P2", 60, 24 * 60),
    ("P3", 4 * 60, 3 * 24 * 60),
    ("P4", 24 * 60, 10 * 24 * 60),
]

TICKET_TIMESTAMPS = [
    "response_due_at",
    "resolution_due_at",
    "sla_paused_at",
    "response_warned_at",
    "response_breached_at",
    "resolution_warned_at",
    "resolution_breached_at",
    "jira_synced_at",
]


def _now_ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=nullable
    )


def upgrade() -> None:
    op.add_column("users", sa.Column("email_prefs", JSONB(), server_default="{}", nullable=False))
    op.add_column("ticket_types", sa.Column("jira_project_key", sa.String(40)))
    op.add_column("ticket_types", sa.Column("jira_issue_type", sa.String(80)))

    for column in TICKET_TIMESTAMPS:
        op.add_column("tickets", sa.Column(column, sa.DateTime(timezone=True)))
    op.add_column(
        "tickets",
        sa.Column("sla_paused_seconds", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column("tickets", sa.Column("jira_key", sa.String(40)))
    op.add_column("tickets", sa.Column("jira_status", sa.String(80)))
    op.add_column("tickets", sa.Column("jira_status_category", sa.String(20)))
    op.add_column("tickets", sa.Column("jira_assignee", sa.String(200)))
    op.create_index("ix_tickets_response_due_at", "tickets", ["response_due_at"])
    op.create_index("ix_tickets_resolution_due_at", "tickets", ["resolution_due_at"])
    op.create_index("ix_tickets_jira_key", "tickets", ["jira_key"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("ticket_id", sa.Uuid(), sa.ForeignKey("tickets.id", ondelete="CASCADE")),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("body", sa.Text(), server_default="", nullable=False),
        _now_ts("created_at"),
        sa.Column("read_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"])
    op.create_index("ix_notifications_ticket_id", "notifications", ["ticket_id"])
    # the bell's "unread" lookup
    op.create_index(
        "ix_notifications_unread",
        "notifications",
        ["user_id"],
        postgresql_where=sa.text("read_at IS NULL"),
    )

    op.create_table(
        "email_outbox",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("to_address", sa.String(320), nullable=False),
        sa.Column("subject", sa.String(300), nullable=False),
        sa.Column("text_body", sa.Text(), nullable=False),
        sa.Column("html_body", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        _now_ts("created_at"),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        _now_ts("next_attempt_at"),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.Text()),
    )
    op.create_index("ix_email_outbox_next_attempt_at", "email_outbox", ["next_attempt_at"])
    op.create_index("ix_email_outbox_sent_at", "email_outbox", ["sent_at"])

    policies = op.create_table(
        "sla_policies",
        sa.Column("priority", sa.String(2), primary_key=True),
        sa.Column("response_minutes", sa.Integer(), nullable=False),
        sa.Column("resolution_minutes", sa.Integer(), nullable=False),
        _now_ts("updated_at"),
        sa.Column("updated_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
    )
    op.bulk_insert(
        policies,
        [{"priority": p, "response_minutes": r, "resolution_minutes": z} for p, r, z in SEED_SLA],
    )
    # existing tickets get due dates from their priority and creation time
    op.execute(
        """
        UPDATE tickets t SET
          response_due_at = t.created_at + make_interval(mins => p.response_minutes),
          resolution_due_at = t.created_at + make_interval(mins => p.resolution_minutes)
        FROM sla_policies p WHERE p.priority = t.priority
        """
    )


def downgrade() -> None:
    op.drop_table("sla_policies")
    op.drop_table("email_outbox")
    op.drop_table("notifications")
    op.drop_index("ix_tickets_jira_key", table_name="tickets")
    op.drop_index("ix_tickets_resolution_due_at", table_name="tickets")
    op.drop_index("ix_tickets_response_due_at", table_name="tickets")
    for column in [
        *TICKET_TIMESTAMPS,
        "sla_paused_seconds",
        "jira_key",
        "jira_status",
        "jira_status_category",
        "jira_assignee",
    ]:
        op.drop_column("tickets", column)
    op.drop_column("ticket_types", "jira_issue_type")
    op.drop_column("ticket_types", "jira_project_key")
    op.drop_column("users", "email_prefs")
