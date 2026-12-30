"""Small response models shared by several routers."""

import uuid
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, BeforeValidator, StringConstraints

from app.models import ResolutionCategory, Service, Team, TicketType, User

Status = Literal[
    "new",
    "triaged",
    "in_progress",
    "waiting_on_user",
    "resolved",
    "closed",
    "rejected",
    "duplicate",
]
Priority = Literal["P1", "P2", "P3", "P4"]


def _one_line(value: Any) -> Any:
    return " ".join(value.split()) if isinstance(value, str) else value


# One line, without stray spaces: titles end up in lists and email subjects.
Title = Annotated[str, BeforeValidator(_one_line), StringConstraints(min_length=3, max_length=200)]


class UserRef(BaseModel):
    id: uuid.UUID
    name: str
    email: str | None

    @classmethod
    def of(cls, user: User | None) -> Self | None:
        return cls(id=user.id, name=user.display_name, email=user.email) if user else None


class TeamRef(BaseModel):
    id: uuid.UUID
    name: str

    @classmethod
    def of(cls, team: Team | None) -> Self | None:
        return cls(id=team.id, name=team.name) if team else None


class ServiceRef(BaseModel):
    id: uuid.UUID
    name: str

    @classmethod
    def of(cls, service: Service | None) -> Self | None:
        return cls(id=service.id, name=service.name) if service else None


class CategoryRef(BaseModel):
    id: uuid.UUID
    name: str

    @classmethod
    def of(cls, category: ResolutionCategory | None) -> Self | None:
        return cls(id=category.id, name=category.name) if category else None


class TicketTypeRef(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    icon: str
    color: str

    @classmethod
    def of(cls, t: TicketType) -> Self:
        return cls(id=t.id, key=t.key, name=t.name, icon=t.icon, color=t.color)


def model_dump_set(model: BaseModel) -> dict[str, Any]:
    """Only the fields the client actually sent (to tell 'set to null' from 'not given')."""
    return {k: getattr(model, k) for k in model.model_fields_set}
