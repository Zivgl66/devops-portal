"""A request gives its database connection back before the response is sent."""

import asyncio
import contextlib
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tests.conftest import Actors
from tests.test_tickets import open_ticket


async def while_responding(
    app: FastAPI, path: str, headers: dict[str, str], measure: Callable[[], int]
) -> int:
    """GET `path` and return `measure()` as the first bytes of the body go out.

    This calls the app directly: httpx's ASGITransport only returns once the whole body has been
    sent, and a live stream never ends.
    """
    measured: asyncio.Future[int] = asyncio.get_running_loop().create_future()

    async def receive() -> dict:
        await asyncio.Event().wait()  # the browser stays connected
        raise AssertionError("unreachable")

    async def send(message: dict) -> None:
        if message["type"] == "http.response.start":
            assert message["status"] == 200
        elif not measured.done():
            measured.set_result(measure())

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("127.0.0.1", 1),
        "server": ("test", 80),
    }
    request = asyncio.create_task(app(scope, receive, send))
    try:
        await asyncio.wait({request, measured}, timeout=5, return_when=asyncio.FIRST_COMPLETED)
        assert measured.done(), "no response within 5 seconds"
        return measured.result()
    finally:
        request.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await request


@pytest.mark.parametrize("what", ["live stream", "download"])
async def test_no_session_is_held_while_a_response_is_sent(app_factory, db, what):
    """Every open tab keeps a live stream open. When each one held a connection, about 15 tabs
    used up the pool and every other request hung."""
    app = app_factory()
    in_use = 0

    @contextlib.asynccontextmanager
    async def counted():
        nonlocal in_use
        async with db() as session:
            in_use += 1
            try:
                yield session
            finally:
                in_use -= 1

    app.state.sessionmaker = counted
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        actors = await Actors(client).ready("user")
        path = "/api/notifications/stream"
        if what == "download":
            key = (await open_ticket(actors))["key"]
            log = {"file": ("app.log", b"line\n" * 100)}
            resp = await actors.call("user", "POST", f"/api/tickets/{key}/attachments", files=log)
            path = f"/api/attachments/{resp.json()['attachments'][0]['id']}"
        assert await while_responding(app, path, actors.headers["user"], lambda: in_use) == 0
