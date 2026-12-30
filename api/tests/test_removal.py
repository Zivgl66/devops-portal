"""Taking back a comment or file that was posted by mistake."""

from app.storage import LocalStorage
from tests.test_notifications import inbox, outbox
from tests.test_tickets import PROBLEM, event_types, open_ticket


async def comment(actors, persona: str, key: str, body: str, internal: bool = False) -> str:
    resp = await actors.call(persona, "POST", f"/api/tickets/{key}/comments",
                             json={"body": body, "internal": internal})  # fmt: skip
    assert resp.status_code == 201, resp.text
    return next(a["id"] for a in resp.json()["activity"] if a["body"] == body)


async def attach(actors, persona: str, key: str) -> dict:
    resp = await actors.call(persona, "POST", f"/api/tickets/{key}/attachments",
                             files={"file": ("notes.txt", b"oops", "text/plain")})  # fmt: skip
    assert resp.status_code == 201, resp.text
    return resp.json()["attachments"][-1]


def texts(ticket: dict) -> list[str]:
    return [a["body"] for a in ticket["activity"] if a["kind"] == "comment"]


async def test_a_comment_is_gone_everywhere(actors, db):
    key = (await open_ticket(actors, body=PROBLEM))["key"]
    await actors.call("contributor", "POST", f"/api/tickets/{key}/assign",
                      json={"assignee_id": str(actors.ids["contributor"])})  # fmt: skip
    oops = await comment(actors, "user", key, "The login, by mistake\n\nand 100% more of it")
    await comment(actors, "user", key, "This one stays")
    quoted = [n["body"] for n in (await inbox(actors, "contributor"))["items"]]
    assert any("by mistake" in body for body in quoted)
    emails = len(await outbox(db))

    resp = await actors.call("user", "DELETE", f"/api/tickets/{key}/comments/{oops}")
    assert resp.status_code == 200, resp.text
    assert texts(resp.json()) == ["This one stays"]
    assert event_types(resp.json())[-1] == "comment_removed"
    assert "mistake" not in resp.text
    # not in the assignee's bell, and not in the email that was still waiting
    quoted = [n["body"] for n in (await inbox(actors, "contributor"))["items"]]
    assert quoted[:2] == ["This one stays", "(removed)"]
    left = await outbox(db)
    assert len(left) == emails - 1 and not any("mistake" in e.text_body for e in left)
    again = await actors.call("user", "DELETE", f"/api/tickets/{key}/comments/{oops}")
    assert again.status_code == 404


async def test_who_can_remove_a_comment(actors):
    key = (await open_ticket(actors, body=PROBLEM))["key"]
    other = (await open_ticket(actors, body=PROBLEM))["key"]
    first, second = [await comment(actors, "user", key, text) for text in ("one", "two")]

    async def offered(persona: str) -> list[bool]:
        ticket = (await actors.call(persona, "GET", f"/api/tickets/{key}")).json()
        return [a["can_remove"] for a in ticket["activity"] if a["kind"] == "comment"]

    async def remove(persona: str, ticket: str, id_: str) -> int:
        resp = await actors.call(persona, "DELETE", f"/api/tickets/{ticket}/comments/{id_}")
        return resp.status_code

    assert await offered("user") == [True, True] and await offered("admin") == [True, True]
    assert await offered("contributor") == [False, False]
    assert await remove("contributor", key, first) == 403
    assert await remove("user2", key, first) == 404  # can't see the ticket
    assert await remove("user", other, first) == 404  # it's on another ticket
    assert await remove("user", key, first) == 200
    assert await remove("admin", key, second) == 200


async def test_removing_an_internal_note_stays_internal(actors):
    key = (await open_ticket(actors, body=PROBLEM))["key"]
    note = await comment(actors, "contributor", key, "For the team only", internal=True)
    url = f"/api/tickets/{key}/comments/{note}"
    assert (await actors.call("user", "DELETE", url)).status_code == 404
    resp = await actors.call("contributor", "DELETE", url)
    assert event_types(resp.json())[-1] == "comment_removed"
    seen = (await actors.call("user", "GET", f"/api/tickets/{key}")).json()
    assert "comment_removed" not in event_types(seen)


async def test_a_file_is_deleted_from_the_storage_too(actors, tmp_path):
    key = (await open_ticket(actors, body=PROBLEM))["key"]
    file = await attach(actors, "user", key)
    assert file["can_remove"] and len(list(tmp_path.rglob("*.txt"))) == 1
    url = f"/api/tickets/{key}/attachments/{file['id']}"
    assert (await actors.call("contributor", "DELETE", url)).status_code == 403
    assert (await actors.call("user2", "DELETE", url)).status_code == 404

    resp = await actors.call("user", "DELETE", url)
    assert resp.status_code == 200, resp.text
    assert resp.json()["attachments"] == []
    assert event_types(resp.json())[-2:] == ["attachment_added", "attachment_removed"]
    assert list(tmp_path.rglob("*.txt")) == []
    download = await actors.call("user", "GET", f"/api/attachments/{file['id']}")
    assert download.status_code == 404
    assert (await actors.call("user", "DELETE", url)).status_code == 404


async def test_a_file_stays_listed_when_the_storage_is_down(actors, monkeypatch):
    key = (await open_ticket(actors, body=PROBLEM))["key"]
    file = await attach(actors, "user", key)
    url = f"/api/tickets/{key}/attachments/{file['id']}"

    async def down(self, key: str) -> None:
        raise OSError("storage unreachable")

    with monkeypatch.context() as patch:
        patch.setattr(LocalStorage, "delete", down)
        resp = await actors.call("user", "DELETE", url)
    assert resp.status_code == 502 and "try again" in resp.json()["detail"]
    ticket = (await actors.call("user", "GET", f"/api/tickets/{key}")).json()
    assert len(ticket["attachments"]) == 1 and event_types(ticket)[-1] == "attachment_added"
    assert (await actors.call("user", "DELETE", url)).status_code == 200
