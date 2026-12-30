"""Email during an outage: what gets retried, who's told, and what admins see."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.models import EmailOutbox
from app.worker import EMAIL_ATTEMPTS, deliver_emails
from tests.test_notifications import inbox

NOW = datetime(2026, 11, 6, 17, 0, tzinfo=UTC)  # a Friday afternoon


class Server:
    """A mail server that's down, or that refuses some addresses."""

    def __init__(self, down: bool = False, refuses: tuple[str, ...] = ()) -> None:
        self.down = down
        self.refuses = refuses
        self.tried: list[str] = []
        self.sent: list[str] = []

    async def send(self, to: str, subject: str, text: str, html: str) -> None:
        self.tried.append(to)
        if self.down or to in self.refuses:
            raise ConnectionError("no route to host")
        self.sent.append(to)


async def queue(db, *people: str) -> list[str]:
    addresses = [f"{p}@example.dev" for p in people]
    async with db() as session:
        for to in addresses:
            session.add(
                EmailOutbox(to_address=to, subject="Hello", text_body="t", html_body="h",
                            kind="status", created_at=NOW, next_attempt_at=NOW)
            )  # fmt: skip
            await session.flush()  # keep their order
        await session.commit()
    return addresses


async def run(db, server: Server, start: datetime, end: datetime, every: timedelta) -> None:
    while start <= end:
        async with db() as session:
            await deliver_emails(session, server, start)
        start += every


async def test_an_outage_over_a_weekend_loses_nothing(db):
    everyone = await queue(db, "uma", "dan")
    server = Server(down=True)
    monday = NOW + timedelta(days=2, hours=16)
    await run(db, server, NOW, monday, every=timedelta(minutes=30))
    server.down = False
    await run(db, server, monday, monday + timedelta(hours=1), every=timedelta(minutes=10))
    assert sorted(server.sent) == sorted(everyone)


async def test_a_dead_mail_server_does_not_hold_up_the_other_jobs(db):
    """Each try can take 20 seconds to time out, and SLA alerts wait for the pass to end."""
    everyone = await queue(db, *(f"person{i}" for i in range(10)))
    server = Server(down=True)
    async with db() as session:
        await deliver_emails(session, server, NOW)
    assert server.tried == everyone[:3]

    server.down = False  # the ones that weren't tried go out at once
    async with db() as session:
        assert await deliver_emails(session, server, NOW + timedelta(seconds=15)) == 7


async def test_one_bad_address_does_not_stop_the_rest(db):
    everyone = await queue(db, "gone", "uma", "dan", "left", "eve")
    server = Server(refuses=(everyone[0], everyone[3]))
    async with db() as session:
        assert await deliver_emails(session, server, NOW) == 3
    assert server.sent == [everyone[1], everyone[2], everyone[4]]


async def test_admins_hear_about_it_once_a_day(actors, db):
    await queue(db, "uma", "dan")
    server = Server(down=True)

    async def alerts(persona: str) -> list[dict]:
        items = (await inbox(actors, persona))["items"]
        return [n for n in items if n["kind"] == "email_failing"]

    await run(db, server, NOW, NOW + timedelta(minutes=20), every=timedelta(minutes=1))
    assert await alerts("admin") == []  # a hiccup isn't news
    await run(db, server, NOW + timedelta(minutes=21), NOW + timedelta(hours=20),
              every=timedelta(minutes=10))  # fmt: skip
    (alert,) = await alerts("admin")
    assert alert["title"] == "Some email isn't being delivered"
    assert "no route to host" in alert["body"] and alert["ticket_key"] is None
    assert await alerts("contributor") == []
    async with db() as session:  # and not by email, of course
        assert await session.scalar(select(func.count(EmailOutbox.id))) == 2

    await run(db, server, NOW + timedelta(hours=21), NOW + timedelta(hours=30),
              every=timedelta(minutes=30))  # fmt: skip
    assert len(await alerts("admin")) == 2


async def test_admins_see_what_is_stuck_and_can_retry(actors, db):
    uma, dan = await queue(db, "uma", "dan")
    server = Server(refuses=(uma,))
    await run(db, server, NOW, NOW + timedelta(days=4), every=timedelta(hours=1))
    status = (await actors.call("admin", "GET", "/api/admin/email")).json()
    assert status["unsent"] == 1
    (email,) = status["items"]
    assert email["to"] == uma and email["last_error"] == "ConnectionError: no route to host"
    assert email["attempts"] == EMAIL_ATTEMPTS and email["next_attempt_at"] is None  # gave up

    server.refuses = ()
    status = (await actors.call("admin", "POST", "/api/admin/email/retry")).json()
    assert status["items"][0]["attempts"] == 0 and status["items"][0]["next_attempt_at"]
    async with db() as session:
        assert await deliver_emails(session, server, datetime.now(UTC)) == 1
    assert server.sent == [dan, uma]
    assert (await actors.call("admin", "GET", "/api/admin/email")).json()["unsent"] == 0


async def test_only_admins_see_email(actors):
    for persona in ("user", "contributor"):
        assert (await actors.call(persona, "GET", "/api/admin/email")).status_code == 403
        assert (await actors.call(persona, "POST", "/api/admin/email/retry")).status_code == 403
