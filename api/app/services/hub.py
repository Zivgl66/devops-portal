"""Pushes "you have something new" to open browsers (server-sent events).

Each API process keeps one Postgres connection that LISTENs on the notifications channel. A
NOTIFY (sent in the same transaction that writes the notification) reaches every API replica, and
each one wakes the streams of that user that it holds.
"""

import asyncio
import contextlib
import logging
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator

import asyncpg

from app.config import Settings
from app.db import connect_args
from app.services.notify import CHANNEL

log = logging.getLogger(__name__)


def asyncpg_dsn(sqlalchemy_url: str) -> str:
    return sqlalchemy_url.replace("postgresql+asyncpg://", "postgresql://", 1)


class NotificationHub:
    def __init__(self, settings: Settings) -> None:
        # LISTEN holds the session: a direct connection, not through RDS Proxy
        self._dsn = asyncpg_dsn(settings.sqlalchemy_url(direct=True))
        self._connect_args = connect_args(settings)
        self._queues: dict[str, set[asyncio.Queue[str]]] = defaultdict(set)
        self._task: asyncio.Task[None] | None = None
        self._connected = asyncio.Event()

    async def start(self) -> None:
        self._task = asyncio.create_task(self._listen_forever(), name="notification-hub")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def wait_connected(self) -> None:
        async with asyncio.timeout(10):
            await self._connected.wait()

    async def _listen_forever(self) -> None:
        delay = 1.0
        while True:
            conn = None
            try:
                conn = await asyncpg.connect(self._dsn, **self._connect_args)
                closed = asyncio.Event()
                conn.add_termination_listener(lambda _c, ev=closed: ev.set())
                await conn.add_listener(CHANNEL, self._on_notify)
                self._connected.set()
                delay = 1.0
                await closed.wait()
                log.warning("notification listener connection closed; reconnecting")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # keep trying: the stream falls back to its own polling
                log.warning("notification listener failed (%s); retrying in %.0fs", exc, delay)
            finally:
                self._connected.clear()
                if conn is not None and not conn.is_closed():
                    with contextlib.suppress(Exception):
                        await conn.close()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    def _on_notify(self, _conn: object, _pid: int, _channel: str, payload: str) -> None:
        for queue in list(self._queues.get(payload, ())):
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait("notification")

    @contextlib.asynccontextmanager
    async def subscribe(self, user_id: uuid.UUID) -> AsyncIterator[asyncio.Queue[str]]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=16)
        key = str(user_id)
        self._queues[key].add(queue)
        try:
            yield queue
        finally:
            self._queues[key].discard(queue)
            if not self._queues[key]:
                del self._queues[key]
