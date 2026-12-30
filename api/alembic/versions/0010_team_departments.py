"""which team each directory department belongs to, so renaming or merging teams sticks

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "team_departments",
        sa.Column("department", sa.String(length=200), nullable=False),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["team_id"],
            ["teams.id"],
            name=op.f("fk_team_departments_team_id_teams"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("department", name=op.f("pk_team_departments")),
    )
    op.create_index(op.f("ix_team_departments_team_id"), "team_departments", ["team_id"])
    # until now a department was matched by the team's name
    op.execute("INSERT INTO team_departments (department, team_id) SELECT name, id FROM teams")


def downgrade() -> None:
    op.drop_table("team_departments")
