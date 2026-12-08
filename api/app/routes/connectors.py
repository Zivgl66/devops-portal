"""Admin: integrations as connectors. Git-managed ones are read-only; secrets are write-only."""

import asyncio
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.auth.deps import AdminDep, SessionDep
from app.connectors import store
from app.connectors.catalog import catalog
from app.connectors.types import REGISTRY
from app.models import Connector, ConnectorTest

router = APIRouter(prefix="/api/admin/connectors", tags=["connectors"])


class ConnectorOut(BaseModel):
    name: str
    type: str
    source: Literal["git", "ui", "env"]
    enabled: bool
    in_use: bool  # the connector the app is running on for its type
    config: dict[str, Any]
    secrets: dict[str, bool]  # field -> whether a value is set; values are never returned
    error: str | None
    last_test: dict[str, Any] | None


def _runtime(request: Request):
    return request.app.state.runtime


async def _view(request: Request, session: SessionDep) -> list[ConnectorOut]:
    settings = request.app.state.settings
    connectors = await store.load_all(session, settings)
    tests = {t.name: t for t in (await session.scalars(select(ConnectorTest))).all()}
    in_use = {(c.type, c.name) for t in REGISTRY for c in [store.pick(connectors, t)] if c}
    out = []
    for c in connectors:
        test = tests.get(c.name)
        out.append(
            ConnectorOut(
                name=c.name,
                type=c.type,
                source=c.source,
                enabled=c.enabled,
                in_use=(c.type, c.name) in in_use,
                config=c.config.model_dump() if c.error is None else {},
                secrets=c.secret_state(),
                error=c.error,
                last_test=(
                    {"ok": test.ok, "message": test.message, "tested_at": test.tested_at}
                    if test
                    else None
                ),
            )
        )
    return out


@router.get("/catalog")
async def connector_catalog(_: AdminDep) -> list[dict[str, Any]]:
    """Every integration grouped by category: built types and planned ones (see catalog.py)."""
    return catalog()


@router.get("/types")
async def connector_types(_: AdminDep) -> list[dict[str, Any]]:
    return [t.describe() for t in REGISTRY.values()]


@router.get("")
async def list_connectors(request: Request, _: AdminDep, session: SessionDep) -> list[ConnectorOut]:
    return await _view(request, session)


class ConnectorIn(BaseModel):
    name: str = Field(pattern=store.NAME_PATTERN)
    type: str
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    # New secret values. A field left out keeps its current value; "" clears it.
    secrets: dict[str, str] = Field(default_factory=dict)


def _check(body: ConnectorIn) -> None:
    try:
        store.validate_config(body.type, body.config)
    except store.ConnectorError as exc:
        raise HTTPException(422, str(exc)) from exc
    allowed = set(REGISTRY[body.type].secret_fields)
    if unknown := set(body.secrets) - allowed:
        raise HTTPException(422, f"unknown secret field(s): {', '.join(sorted(unknown))}")


def _git_names(request: Request) -> set[str]:
    return {c.name for c in store.load_git(request.app.state.settings)}


async def _save(
    request: Request, session: SessionDep, row: Connector, body: ConnectorIn, user_id: Any
) -> None:
    settings = request.app.state.settings
    try:
        secrets = store.decrypt_secrets(settings, row.secrets_encrypted)
        for key, value in body.secrets.items():
            if value:
                secrets[key] = value
            else:
                secrets.pop(key, None)
        row.secrets_encrypted = store.encrypt_secrets(settings, secrets)
    except store.ConnectorError as exc:
        raise HTTPException(422, str(exc)) from exc
    row.type, row.enabled = body.type, body.enabled
    row.config = store.validate_config(body.type, body.config).model_dump()
    row.updated_by_id = user_id
    row.updated_at = datetime.now(UTC)
    await session.commit()
    _runtime(request).invalidate()


@router.post("", status_code=201)
async def create_connector(
    body: ConnectorIn, request: Request, admin: AdminDep, session: SessionDep
) -> list[ConnectorOut]:
    _check(body)
    if body.name in _git_names(request):
        raise HTTPException(409, f"{body.name!r} is managed in Git")
    if await session.scalar(select(Connector).where(Connector.name == body.name)):
        raise HTTPException(409, f"a connector named {body.name!r} exists")
    row = Connector(name=body.name, type=body.type)
    session.add(row)
    await _save(request, session, row, body, admin.id)
    return await _view(request, session)


@router.put("/{name}")
async def update_connector(
    name: str, body: ConnectorIn, request: Request, admin: AdminDep, session: SessionDep
) -> list[ConnectorOut]:
    _check(body)
    if name in _git_names(request):
        raise HTTPException(409, f"{name!r} is managed in Git; change it there")
    row = await session.scalar(select(Connector).where(Connector.name == name))
    if row is None:
        raise HTTPException(404, "connector not found")
    if body.name != name or body.type != row.type:
        raise HTTPException(422, "name and type can't change; create a new connector")
    await _save(request, session, row, body, admin.id)
    return await _view(request, session)


@router.delete("/{name}")
async def delete_connector(
    name: str, request: Request, _: AdminDep, session: SessionDep
) -> list[ConnectorOut]:
    if name in _git_names(request):
        raise HTTPException(409, f"{name!r} is managed in Git; remove it there")
    row = await session.scalar(select(Connector).where(Connector.name == name))
    if row is None:
        raise HTTPException(404, "connector not found")
    await session.delete(row)
    await session.commit()
    _runtime(request).invalidate()
    return await _view(request, session)


@router.post("/{name}/test")
async def test_connector(
    name: str, request: Request, _: AdminDep, session: SessionDep
) -> dict[str, Any]:
    """Run the type's health check with the stored config and secrets (read-only calls).
    Agent connectors are tested by the agent container (only it holds their secrets): this
    queues the check and waits for its answer."""
    settings = request.app.state.settings
    found = next((c for c in await store.load_all(session, settings) if c.name == name), None)
    if found is None:
        raise HTTPException(404, "connector not found")
    override = request.app.state.connector_tests.get(found.type)  # tests
    if found.error is None and override is None and REGISTRY[found.type].runs_in == "agent":
        return await _test_in_agent(request, session, name)
    if found.error is not None:
        result = {"ok": False, "message": found.error}
    else:
        outcome = await (override or REGISTRY[found.type].test)(
            settings, found.config, found.secrets
        )
        result = {"ok": outcome.ok, "message": outcome.message}
    row = await session.get(ConnectorTest, name)
    now = datetime.now(UTC)
    if row is None:
        session.add(ConnectorTest(name=name, tested_at=now, **result))
    else:
        row.ok, row.message, row.tested_at = result["ok"], result["message"], now
    await session.commit()
    return {**result, "tested_at": now}


async def _test_in_agent(request: Request, session: SessionDep, name: str) -> dict[str, Any]:
    settings = request.app.state.settings
    now = datetime.now(UTC)
    row = await session.get(ConnectorTest, name)
    if row is None:
        row = ConnectorTest(name=name, ok=False, message="", tested_at=None)
        session.add(row)
    row.requested_at = now
    await session.commit()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + settings.connector_test_wait_seconds
    while loop.time() < deadline:
        await asyncio.sleep(0.5)
        await session.refresh(row)
        if row.tested_at is not None and row.tested_at >= now:
            return {"ok": row.ok, "message": row.message, "tested_at": row.tested_at}
    return {
        "ok": False,
        "message": "The agent hasn't answered yet (is the agent container running?). "
        "The result shows here once it has.",
        "tested_at": None,
    }
