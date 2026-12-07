"""The live-notification hub, with a real Postgres LISTEN/NOTIFY round trip."""

import asyncio
import uuid

from sqlalchemy import text

from app.services.hub import NotificationHub
from app.services.notify import CHANNEL
from tests.conftest import make_settings


async def test_notify_reaches_the_subscriber(engine):
    hub = NotificationHub(make_settings())
    await hub.start()
    try:
        await hub.wait_connected()
        me, someone_else = uuid.uuid4(), uuid.uuid4()
        async with hub.subscribe(me) as mine, hub.subscribe(someone_else) as theirs:
            async with engine.begin() as conn:  # committed, so the NOTIFY is delivered
                await conn.execute(text("SELECT pg_notify(:c, :u)"), {"c": CHANNEL, "u": str(me)})
            async with asyncio.timeout(5):
                assert await mine.get() == "notification"
            assert theirs.empty()
    finally:
        await hub.stop()
