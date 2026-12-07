"""ticketing core: catalog, forms, tickets, timeline, comments, attachments, watchers

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-06
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEARCH = "to_tsvector('english', coalesce(title, '') || ' ' || coalesce(description, ''))"


def _ts(name: str, nullable: bool = False, default: bool = True) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.func.now() if default else None,
        nullable=nullable,
    )


ENVIRONMENTS = [
    {"value": "production", "label": "Production"},
    {"value": "staging", "label": "Staging"},
    {"value": "development", "label": "Development"},
]

SEED_TYPES = [
    {
        "key": "problem",
        "name": "Something is broken",
        "description": "A service, pipeline or environment isn't working.",
        "icon": "alert",
        "color": "rose",
        "fields": [
            {
                "key": "environment",
                "label": "Environment",
                "type": "select",
                "required": True,
                "options": ENVIRONMENTS,
            },
            {
                "key": "impact",
                "label": "How bad is it?",
                "type": "select",
                "required": True,
                "options": [
                    {"value": "blocking", "label": "Blocking: we can't work"},
                    {"value": "degraded", "label": "Degraded: slow or partly broken"},
                    {"value": "minor", "label": "Minor: annoying but workable"},
                ],
            },
            {
                "key": "started",
                "label": "When did it start?",
                "type": "text",
                "placeholder": "e.g. after today's 10:00 deploy",
            },
            {"key": "tried", "label": "What have you tried?", "type": "textarea"},
            {"key": "link", "label": "Link to a failing build, log or dashboard", "type": "url"},
        ],
    },
    {
        "key": "bug",
        "name": "Report a bug",
        "description": "Something in a tool or platform we run behaves wrongly.",
        "icon": "bug",
        "color": "amber",
        "fields": [
            {
                "key": "environment",
                "label": "Environment",
                "type": "select",
                "required": True,
                "options": ENVIRONMENTS,
            },
            {"key": "steps", "label": "Steps to reproduce", "type": "textarea", "required": True},
            {"key": "expected", "label": "What did you expect?", "type": "textarea"},
            {
                "key": "actual",
                "label": "What happened instead?",
                "type": "textarea",
                "required": True,
            },
            {"key": "link", "label": "Link (build, log, screenshot)", "type": "url"},
        ],
    },
    {
        "key": "feature",
        "name": "Request a feature",
        "description": "An improvement to our platform, pipelines or tooling.",
        "icon": "sparkles",
        "color": "sky",
        "fields": [
            {
                "key": "problem",
                "label": "What problem would this solve?",
                "type": "textarea",
                "required": True,
            },
            {"key": "proposal", "label": "What do you have in mind?", "type": "textarea"},
            {"key": "who_benefits", "label": "Who benefits?", "type": "text"},
            {"key": "needed_by", "label": "Needed by", "type": "date"},
        ],
    },
    {
        "key": "new-service",
        "name": "Request a new service",
        "description": "Infrastructure, a pipeline or an environment for something new.",
        "icon": "boxes",
        "color": "teal",
        "fields": [
            {
                "key": "service_name",
                "label": "Service name",
                "type": "text",
                "required": True,
                "placeholder": "e.g. payments-gateway",
            },
            {"key": "purpose", "label": "What does it do?", "type": "textarea", "required": True},
            {
                "key": "components",
                "label": "What do you need?",
                "type": "multiselect",
                "required": True,
                "options": [
                    {"value": "repo", "label": "Git repository"},
                    {"value": "pipeline", "label": "CI/CD pipeline"},
                    {"value": "namespace", "label": "Kubernetes namespace"},
                    {"value": "database", "label": "Database"},
                    {"value": "dns", "label": "DNS / ingress"},
                    {"value": "monitoring", "label": "Monitoring & alerts"},
                    {"value": "secrets", "label": "Secrets"},
                ],
            },
            {
                "key": "database_engine",
                "label": "Database engine",
                "type": "select",
                "show_if": {"field": "components", "equals": "database"},
                "options": [
                    {"value": "postgres", "label": "PostgreSQL"},
                    {"value": "mysql", "label": "MySQL"},
                    {"value": "redis", "label": "Redis"},
                    {"value": "other", "label": "Other"},
                ],
            },
            {
                "key": "environments",
                "label": "Environments",
                "type": "multiselect",
                "required": True,
                "options": ENVIRONMENTS,
            },
            {"key": "needed_by", "label": "Needed by", "type": "date"},
            {"key": "notes", "label": "Anything else?", "type": "textarea"},
        ],
    },
]

SEED_CATEGORIES = [
    ("Fixed", "A defect or outage was fixed."),
    ("Configuration change", "Fixed by changing configuration, access or limits."),
    ("Delivered", "The requested feature or service was delivered."),
    ("Workaround provided", "Unblocked with a workaround; a permanent fix may follow."),
    ("Guidance given", "Answered or explained; nothing needed changing."),
    ("Third-party issue", "Caused by a vendor or external service."),
    ("Could not reproduce", "We couldn't reproduce or confirm the problem."),
    ("Won't do", "Declined, out of scope, or not worth the cost."),
]


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("team_locked", sa.Boolean(), server_default="false", nullable=False)
    )
    op.add_column("users", sa.Column("department_synced_at", sa.DateTime(timezone=True)))

    op.create_table(
        "services",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("owner_team_id", sa.Uuid(), sa.ForeignKey("teams.id", ondelete="SET NULL")),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        _ts("created_at"),
        sa.UniqueConstraint("name", name="uq_services_name"),
    )

    categories = op.create_table(
        "resolution_categories",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.UniqueConstraint("name", name="uq_resolution_categories_name"),
    )

    types = op.create_table(
        "ticket_types",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("key", sa.String(40), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("icon", sa.String(40), server_default="ticket", nullable=False),
        sa.Column("color", sa.String(20), server_default="slate", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("default_assignee_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("key", name="uq_ticket_types_key"),
    )

    forms = op.create_table(
        "form_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "ticket_type_id",
            sa.Uuid(),
            sa.ForeignKey("ticket_types.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("fields", JSONB(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        _ts("created_at"),
        sa.UniqueConstraint("ticket_type_id", "version", name="uq_form_versions_ticket_type_id"),
    )
    op.create_index("ix_form_versions_ticket_type_id", "form_versions", ["ticket_type_id"])

    op.execute("CREATE SEQUENCE ticket_number_seq START 1001")
    op.create_table(
        "tickets",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "number",
            sa.Integer(),
            server_default=sa.text("nextval('ticket_number_seq')"),
            nullable=False,
        ),
        sa.Column(
            "ticket_type_id",
            sa.Uuid(),
            sa.ForeignKey("ticket_types.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "form_version_id",
            sa.Uuid(),
            sa.ForeignKey("form_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("fields", JSONB(), server_default="{}", nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("priority", sa.String(2), nullable=False),
        sa.Column(
            "requester_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("team_id", sa.Uuid(), sa.ForeignKey("teams.id", ondelete="SET NULL")),
        sa.Column("service_id", sa.Uuid(), sa.ForeignKey("services.id", ondelete="SET NULL")),
        sa.Column("assignee_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "resolution_category_id",
            sa.Uuid(),
            sa.ForeignKey("resolution_categories.id", ondelete="SET NULL"),
        ),
        sa.Column("root_cause", sa.Text()),
        sa.Column("resolution_notes", sa.Text()),
        sa.Column("duplicate_of_id", sa.Uuid(), sa.ForeignKey("tickets.id", ondelete="SET NULL")),
        _ts("created_at"),
        _ts("updated_at"),
        _ts("first_response_at", nullable=True, default=False),
        _ts("resolved_at", nullable=True, default=False),
        _ts("closed_at", nullable=True, default=False),
        sa.Column("search", TSVECTOR(), sa.Computed(SEARCH, persisted=True)),
        sa.UniqueConstraint("number", name="uq_tickets_number"),
    )
    for column in (
        "ticket_type_id",
        "status",
        "priority",
        "requester_id",
        "team_id",
        "service_id",
        "assignee_id",
        "created_at",
    ):
        op.create_index(f"ix_tickets_{column}", "tickets", [column])
    op.create_index("ix_tickets_search", "tickets", ["search"], postgresql_using="gin")
    op.execute("ALTER SEQUENCE ticket_number_seq OWNED BY tickets.number")

    op.create_table(
        "ticket_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "ticket_id",
            sa.Uuid(),
            sa.ForeignKey("tickets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("type", sa.String(40), nullable=False),
        sa.Column("data", JSONB(), server_default="{}", nullable=False),
        sa.Column("internal", sa.Boolean(), server_default="false", nullable=False),
        _ts("created_at"),
    )
    op.create_index("ix_ticket_events_ticket_id", "ticket_events", ["ticket_id"])
    op.create_index("ix_ticket_events_created_at", "ticket_events", ["created_at"])

    op.create_table(
        "comments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "ticket_id",
            sa.Uuid(),
            sa.ForeignKey("tickets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("internal", sa.Boolean(), server_default="false", nullable=False),
        _ts("created_at"),
    )
    op.create_index("ix_comments_ticket_id", "comments", ["ticket_id"])

    op.create_table(
        "attachments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "ticket_id",
            sa.Uuid(),
            sa.ForeignKey("tickets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("uploaded_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(120), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("storage_key", sa.String(500), nullable=False),
        _ts("created_at"),
    )
    op.create_index("ix_attachments_ticket_id", "attachments", ["ticket_id"])

    op.create_table(
        "watchers",
        sa.Column(
            "ticket_id",
            sa.Uuid(),
            sa.ForeignKey("tickets.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        _ts("created_at"),
    )
    op.create_index("ix_watchers_user_id", "watchers", ["user_id"])

    # --- seed data: a working portal out of the box --------------------------------------
    op.bulk_insert(
        categories,
        [
            {"id": uuid.uuid4(), "name": name, "description": desc, "sort_order": i}
            for i, (name, desc) in enumerate(SEED_CATEGORIES)
        ],
    )
    type_rows, form_rows = [], []
    for i, t in enumerate(SEED_TYPES):
        type_id = uuid.uuid4()
        type_rows.append(
            {
                "id": type_id,
                "key": t["key"],
                "name": t["name"],
                "description": t["description"],
                "icon": t["icon"],
                "color": t["color"],
                "sort_order": i,
            }
        )
        form_rows.append(
            {"id": uuid.uuid4(), "ticket_type_id": type_id, "version": 1, "fields": t["fields"]}
        )
    op.bulk_insert(types, type_rows)
    op.bulk_insert(forms, form_rows)


def downgrade() -> None:
    for table in (
        "watchers",
        "attachments",
        "comments",
        "ticket_events",
        "tickets",
        "form_versions",
        "ticket_types",
        "resolution_categories",
        "services",
    ):
        op.drop_table(table)
    op.drop_column("users", "department_synced_at")
    op.drop_column("users", "team_locked")
