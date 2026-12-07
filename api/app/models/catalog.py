"""Things admins configure: ticket types and their forms, services, resolution categories."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.user import Team, User


class Service(Base):
    """An entry in the service catalog. Tickets can point at one."""

    __tablename__ = "services"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    owner_team_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("teams.id", ondelete="SET NULL")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Where the service lives, per connector type (see app/agent/infra.py), e.g.
    # {"kubernetes": {"connector": "kubernetes", "namespace": "payments", "deployment": "api"}}
    infra: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    owner_team: Mapped[Team | None] = relationship(lazy="joined")


class ResolutionCategory(Base):
    """Why a ticket was resolved. Required when resolving; drives the 'reasons' metrics."""

    __tablename__ = "resolution_categories"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class TicketType(Base):
    """A kind of request (problem, bug, ...). Its form lives in versioned FormVersion rows."""

    __tablename__ = "ticket_types"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    icon: Mapped[str] = mapped_column(String(40), default="ticket", server_default="ticket")
    color: Mapped[str] = mapped_column(String(20), default="slate", server_default="slate")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    default_assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Run the diagnosis agent automatically on new tickets of this type (with a mapped service)
    agent_auto_run: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Defaults for "Create Jira issue" on tickets of this type (fall back to the global settings)
    jira_project_key: Mapped[str | None] = mapped_column(String(40))
    jira_issue_type: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    default_assignee: Mapped[User | None] = relationship(lazy="joined")


class FormVersion(Base):
    """An immutable snapshot of a ticket type's form. Tickets keep the version they used."""

    __tablename__ = "form_versions"
    __table_args__ = (UniqueConstraint("ticket_type_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    ticket_type_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ticket_types.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
