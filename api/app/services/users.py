import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.models import Team, TeamDepartment, User
from app.services.graph import GraphClient, GraphError

log = logging.getLogger(__name__)

# How stale last_seen_at may get before a request refreshes it (avoids a write per request).
SEEN_REFRESH = timedelta(minutes=5)
# How often a user's department is re-read from Microsoft Graph.
DEPARTMENT_REFRESH = timedelta(hours=24)


async def team_id_for(session: AsyncSession, department: str) -> uuid.UUID:
    """The team a directory department belongs to. The first time, that's the team with the same
    name (created if there is none); after that it stays the same team, whatever admins rename it
    to or merge it into. Race-safe."""
    linked = select(TeamDepartment.team_id).where(TeamDepartment.department == department)
    team_id = await session.scalar(linked)
    if team_id is None:
        await session.execute(
            pg_insert(Team)
            .values(id=uuid.uuid4(), name=department)
            .on_conflict_do_nothing(index_elements=[Team.name])
        )
        same_name = select(Team.id).where(Team.name == department).scalar_subquery()
        await session.execute(
            pg_insert(TeamDepartment)
            .values(department=department, team_id=same_name)
            .on_conflict_do_nothing(index_elements=[TeamDepartment.department])
        )
        team_id = await session.scalar(linked)
    assert team_id is not None
    return team_id


async def _department(
    principal: Principal, user: User | None, graph: GraphClient | None, now: datetime
) -> tuple[str | None, bool]:
    """(department, looked_up_in_graph). Dev tokens carry the department; Entra needs Graph."""
    if principal.department:
        return principal.department, False
    if graph is None or (user is not None and user.team_locked):
        return None, False
    if (
        user is not None
        and user.department_synced_at
        and (now - user.department_synced_at < DEPARTMENT_REFRESH)
    ):
        return None, False
    try:
        return await graph.department(principal.oid), True
    except GraphError as exc:
        log.warning("could not read department for %s from Graph: %s", principal.oid, exc)
        return None, False


async def sync_user(
    session: AsyncSession, principal: Principal, graph: GraphClient | None = None
) -> User:
    """Create or refresh the local user row from the caller's verified token."""
    now = datetime.now(UTC)
    query = select(User).where(User.entra_oid == principal.oid)
    user = await session.scalar(query)
    department, from_graph = await _department(principal, user, graph, now)

    if user is None:
        team_id = await team_id_for(session, department) if department else None
        await session.execute(
            pg_insert(User)
            .values(
                id=uuid.uuid4(),
                entra_oid=principal.oid,
                email=principal.email,
                display_name=principal.name,
                role=principal.role.value,
                team_id=team_id,
                last_seen_at=now,
                department_synced_at=now if from_graph else None,
            )
            .on_conflict_do_nothing(index_elements=[User.entra_oid])
        )
        await session.commit()
        user = await session.scalar(query.execution_options(populate_existing=True))
        assert user is not None
        return user

    dirty = False
    if user.display_name != principal.name:
        user.display_name, dirty = principal.name, True
    if user.email != principal.email:
        user.email, dirty = principal.email, True
    if user.role != principal.role.value:
        user.role, dirty = principal.role.value, True
    if from_graph:
        user.department_synced_at, dirty = now, True
    if department and not user.team_locked:
        team_id = await team_id_for(session, department)
        if user.team_id != team_id:
            user.team_id, dirty = team_id, True

    if dirty or now - user.last_seen_at > SEEN_REFRESH:
        user.last_seen_at = now
        await session.commit()
        await session.refresh(user)
    return user
