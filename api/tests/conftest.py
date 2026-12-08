"""Test setup: a fresh Postgres database per run, migrated with the real Alembic scripts.

Needs Postgres reachable at PORTAL_TEST_DATABASE_URL (default: the compose `db` service on
localhost:5433). Start it with `docker compose up -d db` from the repo root.
"""

import asyncio
import os
import secrets
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import Settings
from app.connectors.runtime import Runtime
from app.llm.client import Embedder, EmbeddingsSpec, make_llm_client, test_http_client
from app.main import create_app
from app.services.assistant import Assistant
from scripts import fake_llm

TEST_DB_URL = os.environ.get(
    "PORTAL_TEST_DATABASE_URL",
    "postgresql+asyncpg://portal@localhost:5433/devops_portal_test",
)
API_DIR = Path(__file__).resolve().parents[1]
# throwaway values made per run, so no secret-shaped literal sits in the repo
DEV_AUTH_SECRET = secrets.token_urlsafe(32)
LLM_KEY = secrets.token_hex(8)


async def _recreate_database(url: str) -> None:
    parsed = make_url(url)
    admin = create_async_engine(parsed.set(database="postgres"), isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f'DROP DATABASE IF EXISTS "{parsed.database}" WITH (FORCE)'))
        await conn.execute(text(f'CREATE DATABASE "{parsed.database}"'))
    await admin.dispose()


def _migrate(url: str) -> None:
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
async def engine() -> AsyncIterator[AsyncEngine]:
    await _recreate_database(TEST_DB_URL)
    await asyncio.to_thread(_migrate, TEST_DB_URL)  # alembic's env.py runs its own event loop
    eng = create_async_engine(TEST_DB_URL)
    yield eng
    await eng.dispose()


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "env": "test",
        "database_url": TEST_DB_URL,
        "auth_mode": "dev",
        "dev_auth_secret": DEV_AUTH_SECRET,
        # the assistant talks to scripts/fake_llm.py in-process (see make_assistant)
        "llm_provider": "litellm",
        "llm_base_url": "http://fake-llm",
        "llm_api_key": LLM_KEY,
        "llm_embedding_model": "fake-embed",
        # no job loop in the api under test, and no agent container to wait for
        "background_jobs": "off",
        "agent_action_wait_seconds": 0,
        "connector_test_wait_seconds": 0.6,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def make_assistant(settings: Settings, spec: EmbeddingsSpec | None = None) -> Assistant:
    """The real Assistant, wired to the fake gateway app without a network."""
    client = (
        make_llm_client(
            settings, http_client=test_http_client(httpx2.ASGITransport(app=fake_llm.app))
        )
        if settings.llm_configured
        else None
    )
    spec = spec or EmbeddingsSpec.from_settings(settings)
    embedder = (
        Embedder(spec, transport=httpx.ASGITransport(app=fake_llm.app))
        if spec is not None and spec.model
        else None
    )
    return Assistant(settings, client, embedder)


@pytest.fixture
async def connection(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """One transaction per test, rolled back at the end: tests never see each other's rows,
    and the data seeded by the migrations (ticket types, categories) stays put."""
    async with engine.connect() as conn:
        transaction = await conn.begin()
        try:
            yield conn
        finally:
            await transaction.rollback()


@pytest.fixture
def db(connection: AsyncConnection) -> async_sessionmaker[AsyncSession]:
    """Sessions that share the test's transaction (app commits become savepoints)."""
    return async_sessionmaker(
        bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )


@pytest.fixture
async def app_factory(
    engine: AsyncEngine, db: async_sessionmaker[AsyncSession], tmp_path: Path
) -> AsyncIterator[Callable[..., FastAPI]]:
    def build(**setting_overrides: Any) -> FastAPI:
        setting_overrides.setdefault("storage_local_path", str(tmp_path / "attachments"))
        settings = make_settings(**setting_overrides)
        application = create_app(settings)
        application.state.runtime = Runtime(settings, factory=make_assistant)
        application.state.engine = engine
        application.state.sessionmaker = db
        return application

    yield build


@pytest.fixture
async def client(app_factory: Callable[..., FastAPI]) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app_factory()), base_url="http://test") as c:
        yield c


async def dev_headers(client: AsyncClient, persona: str) -> dict[str, str]:
    resp = await client.post("/api/auth/dev/login", json={"persona": persona})
    resp.raise_for_status()
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


class Actors:
    """Signed-in dev personas for a test. Each one's user row exists once `ready()` ran."""

    def __init__(self, client: AsyncClient) -> None:
        self.client = client
        self.headers: dict[str, dict[str, str]] = {}
        self.ids: dict[str, str] = {}

    async def ready(self, *personas: str) -> "Actors":
        for p in personas:
            self.headers[p] = await dev_headers(self.client, p)
            me = await self.client.get("/api/me", headers=self.headers[p])
            self.ids[p] = me.json()["id"]
        return self

    async def call(self, persona: str, method: str, url: str, **kwargs: Any) -> Any:
        return await self.client.request(method, url, headers=self.headers[persona], **kwargs)


@pytest.fixture
async def actors(client: AsyncClient) -> Actors:
    return await Actors(client).ready("admin", "contributor", "user", "user2")


AGENT_KEY = Fernet.generate_key().decode()


@pytest.fixture
async def env(app_factory, tmp_path):
    """(actors, app): an app with a kubernetes connector to the fake API server."""
    folder = tmp_path / "connectors"
    folder.mkdir()
    app = app_factory(connectors_encryption_key=AGENT_KEY, connectors_path=str(folder))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        actors = await Actors(c).ready("admin", "contributor", "user")
        yield actors, app
