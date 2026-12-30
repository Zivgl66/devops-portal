import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Team(Base):
    __tablename__ = "teams"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TeamDepartment(Base):
    """A department in the directory and the team its people belong to. Renaming a team leaves
    this alone and merging teams moves it, so the next directory sync doesn't undo either."""

    __tablename__ = "team_departments"

    department: Mapped[str] = mapped_column(String(200), primary_key=True)
    team_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), index=True
    )


class User(Base):
    """A person who has signed in at least once. Identity comes from Entra (oid)."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    entra_oid: Mapped[str] = mapped_column(String(64), unique=True)
    email: Mapped[str | None] = mapped_column(String(320))
    display_name: Mapped[str] = mapped_column(String(200))
    # Effective role from the last token seen (admin | contributor | user). The token is the
    # source of truth on every request; this copy is for listings and notifications.
    role: Mapped[str] = mapped_column(String(20), default="user")
    team_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("teams.id", ondelete="SET NULL"), index=True
    )
    # Set when an admin picks the team by hand: the directory's department no longer moves them.
    team_locked: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    department_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Email on/off per notification category; a missing key means on.
    email_prefs: Mapped[dict[str, bool]] = mapped_column(JSONB, default=dict, server_default="{}")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    team: Mapped[Team | None] = relationship(lazy="joined")
