"""connector tests the agent container runs: the api asks (requested_at), the agent answers

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "connector_tests", sa.Column("requested_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.alter_column("connector_tests", "tested_at", nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM connector_tests WHERE tested_at IS NULL")
    op.alter_column("connector_tests", "tested_at", nullable=False)
    op.drop_column("connector_tests", "requested_at")
