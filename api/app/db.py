"""Database connections.

The database is any Postgres 16 with pgvector: the compose/kind container locally, AWS RDS for
PostgreSQL in production. Settings (app/config.py) give either a full PORTAL_DATABASE_URL or the
parts (host, port, name, user, password), plus TLS, pool size and a statement timeout.

Two kinds of connection:
* **pooled** (the API's requests): fine through RDS Proxy;
* **direct** (the API's LISTEN connection, the worker, migrations): they hold session state
  (LISTEN, advisory locks), which pins RDS Proxy connections, so they go to
  PORTAL_DATABASE_DIRECT_HOST (the instance/cluster endpoint) when it is set.
"""

import ssl
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request
from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import Settings


def ssl_context(settings: Settings) -> ssl.SSLContext | bool | None:
    """What asyncpg's `ssl` argument should be for the configured sslmode."""
    mode = settings.database_sslmode
    if mode == "disable":
        return False
    if mode == "require":  # encrypted, server not verified
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    ctx = ssl.create_default_context(cafile=settings.database_ssl_root_cert or None)
    ctx.check_hostname = mode == "verify-full"
    return ctx


def connect_args(settings: Settings) -> dict[str, Any]:
    args: dict[str, Any] = {}
    tls = ssl_context(settings)
    if tls is not None:
        args["ssl"] = tls
    if settings.database_statement_timeout_ms:
        args["server_settings"] = {"statement_timeout": str(settings.database_statement_timeout_ms)}
    return args


def make_engine(settings: Settings, *, direct: bool = False) -> AsyncEngine:
    return create_async_engine(
        settings.sqlalchemy_url(direct=direct),
        pool_pre_ping=True,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        connect_args=connect_args(settings),
    )


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def lock_row(session: AsyncSession, model: Any, where: ColumnElement[bool]) -> None:
    """Claim a row before changing it: others who want to change it wait until we commit.

    Load the row after this call, not before, so every check sees what the previous change left
    behind. (One joined SELECT ... FOR UPDATE isn't enough: after a wait Postgres re-reads only
    the locked table, not the joined ones.) Adding rows that point at this one isn't blocked.
    """
    await session.execute(select(model.id).where(where).with_for_update(key_share=True))


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session
