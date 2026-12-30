from uuid import UUID

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.models import EmailOutbox, Ticket, User
from tests.conftest import Actors
from tests.test_tickets import PROBLEM, move, open_ticket


async def inbox(actors: Actors, persona: str) -> dict:
    return (await actors.call(persona, "GET", "/api/notifications")).json()


async def outbox(db) -> list[EmailOutbox]:
    async with db() as session:
        return list((await session.scalars(select(EmailOutbox).order_by(EmailOutbox.id))).all())


async def test_new_ticket_notifies_the_team(actors, db):
    t = await open_ticket(actors, body={**PROBLEM, "priority": "P1"})
    for persona in ("admin", "contributor"):
        box = await inbox(actors, persona)
        assert box["unread"] == 1
        item = box["items"][0]
        assert item["title"] == f"New P1 ticket {t['key']}: {PROBLEM['title']}"
        assert item["ticket_key"] == t["key"] and item["kind"] == "ticket_created"
    assert (await inbox(actors, "user"))["unread"] == 0  # not the requester
    emails = await outbox(db)
    assert {e.to_address for e in emails} == {
        "ada.admin@example.dev",
        "cole.contributor@example.dev",
    }
    assert all(e.sent_at is None for e in emails)  # the worker sends them


async def test_team_inbox_gets_one_email(app_factory, db):
    app = app_factory(notify_team_email="devops-team@example.dev")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        actors = await Actors(c).ready("admin", "contributor", "user")
        await open_ticket(actors, body=PROBLEM)
        assert (await inbox(actors, "contributor"))["unread"] == 1  # the bell still rings
    assert [e.to_address for e in await outbox(db)] == ["devops-team@example.dev"]


async def test_email_preferences(actors, db):
    prefs = (await actors.call("user", "GET", "/api/me/email-prefs")).json()
    assert {p["key"] for p in prefs} == {"comment", "status"}  # team-only ones hidden
    team_prefs = (await actors.call("contributor", "GET", "/api/me/email-prefs")).json()
    assert {p["key"] for p in team_prefs} >= {"new_ticket", "assigned", "sla"}

    resp = await actors.call(
        "contributor", "PUT", "/api/me/email-prefs", json={"prefs": {"new_ticket": False}}
    )
    assert next(p for p in resp.json() if p["key"] == "new_ticket")["enabled"] is False
    bad = await actors.call("user", "PUT", "/api/me/email-prefs", json={"prefs": {"spam": True}})
    assert bad.status_code == 422

    await open_ticket(actors, body=PROBLEM)
    assert (await inbox(actors, "contributor"))["unread"] == 1  # in-app always on
    assert [e.to_address for e in await outbox(db)] == ["ada.admin@example.dev"]


async def test_conversation_notifications(actors):
    t = await open_ticket(actors)
    key = t["key"]
    await actors.call("user", "POST", f"/api/tickets/{key}/watchers",
                      json={"user_id": actors.ids["user2"]})  # fmt: skip
    await actors.call("contributor", "POST", f"/api/tickets/{key}/assign",
                      json={"assignee_id": actors.ids["contributor"]})  # fmt: skip
    assert (await inbox(actors, "user2"))["items"][0]["kind"] == "watcher_added"

    # the team asks a question: the requester is asked, the watcher sees a status change
    await move(actors, "contributor", key, "waiting_on_user", comment="Which account?")
    assert (await inbox(actors, "user"))["items"][0]["kind"] == "waiting_on_you"
    assert (await inbox(actors, "user2"))["items"][0]["kind"] == "status"

    # internal notes never reach the requester or plain watchers
    before = (await inbox(actors, "user"))["unread"]
    await actors.call("admin", "POST", f"/api/tickets/{key}/comments",
                      json={"body": "check quota", "internal": True})  # fmt: skip
    assert (await inbox(actors, "user"))["unread"] == before
    assert (await inbox(actors, "user2"))["items"][0]["kind"] != "internal_note"
    assert (await inbox(actors, "contributor"))["items"][0]["kind"] == "internal_note"

    # the requester replies: the assignee gets one "replied" notification, not two
    await actors.call("user", "POST", f"/api/tickets/{key}/comments", json={"body": "prod"})
    cole = (await inbox(actors, "contributor"))["items"]
    assert cole[0]["kind"] == "requester_replied"
    assert cole[0]["title"] == f"Uma User replied on {key}"
    assert cole[1]["kind"] != "comment"
    assert (await inbox(actors, "user2"))["items"][0]["kind"] == "comment"


async def test_a_reply_on_a_finished_ticket_reaches_the_team(actors, db):
    """It's not in the queue any more, and nobody was assigned."""
    t = await open_ticket(actors, body=PROBLEM)
    key, comments = t["key"], f"/api/tickets/{t['key']}/comments"
    await move(actors, "contributor", key, "rejected", comment="We don't support staging")
    queue = (await actors.call("contributor", "GET", "/api/tickets?status=open")).json()
    assert key not in [row["key"] for row in queue["items"]]
    before = (await inbox(actors, "admin"))["unread"]

    # whoever rejected it hears about it, not the whole team
    await actors.call("user", "POST", comments, json={"body": "But it blocks our release"})
    cole = (await inbox(actors, "contributor"))["items"][0]
    assert cole["title"] == f"Uma User replied on {key}, which is rejected"
    assert cole["body"] == "But it blocks our release"
    assert (await inbox(actors, "admin"))["unread"] == before

    # an assignee hears about it first, and once
    await actors.call("admin", "POST", f"/api/tickets/{key}/assign",
                      json={"assignee_id": actors.ids["admin"]})  # fmt: skip
    await actors.call("user", "POST", comments, json={"body": "Any news?"})
    ada = (await inbox(actors, "admin"))["items"]
    assert [n["body"] for n in ada].count("Any news?") == 1
    assert (await inbox(actors, "contributor"))["items"][0]["body"] != "Any news?"

    # nobody who worked on it is left: everyone on the team hears about it
    async with db() as session:
        ticket = await session.get(Ticket, UUID(t["id"]))
        ticket.assignee_id = None
        cole = await session.get(User, UUID(actors.ids["contributor"]))
        cole.role = "user"
        await session.commit()
    await actors.call("user", "POST", comments, json={"body": "Hello?"})
    assert (await inbox(actors, "admin"))["items"][0]["body"] == "Hello?"


async def test_resolve_asks_the_requester_to_confirm(actors):
    t = await open_ticket(actors)
    cats = (await actors.call("contributor", "GET", "/api/resolution-categories")).json()
    await move(actors, "contributor", t["key"], "resolved",
               resolution_category_id=cats[0]["id"], root_cause="x",
               resolution_notes="All set up.")  # fmt: skip
    item = (await inbox(actors, "user"))["items"][0]
    assert item["kind"] == "resolved" and item["body"] == "All set up."


async def test_mark_read(actors):
    await open_ticket(actors, body=PROBLEM)
    await open_ticket(actors, body=PROBLEM)
    box = await inbox(actors, "contributor")
    assert box["unread"] == 2
    first = box["items"][0]["id"]
    resp = await actors.call("contributor", "POST", f"/api/notifications/{first}/read")
    assert resp.json() == {"unread": 1}
    assert (
        await actors.call("admin", "POST", f"/api/notifications/{first}/read")
    ).status_code == 404
    await actors.call("contributor", "POST", "/api/notifications/read-all")
    assert (await inbox(actors, "contributor"))["unread"] == 0


async def test_email_content_is_escaped(actors, db):
    await open_ticket(actors, body={**PROBLEM, "title": "Deploy <script>alert(1)</script> fails"})
    email = (await outbox(db))[0]
    assert "<script>" not in email.html_body
    assert "&lt;script&gt;" in email.html_body
    assert "http://localhost:3030/tickets/OPS-" in email.text_body
