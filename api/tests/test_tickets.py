import pytest

from app.services.tickets import parse_ticket_ref
from tests.conftest import Actors

NEW_SERVICE = {
    "type": "new-service",
    "title": "Set up payments-gateway",
    "description": "We are launching card payments next month.",
    "priority": "P2",
    "fields": {
        "service_name": "payments-gateway",
        "purpose": "Takes card payments",
        "components": ["repo", "database", "pipeline"],
        "database_engine": "postgres",
        "environments": ["staging", "production"],
    },
}
PROBLEM = {
    "type": "problem",
    "title": "Staging deploys hang at the migration step",
    "fields": {"environment": "staging", "impact": "degraded"},
}


async def open_ticket(actors: Actors, persona: str = "user", body: dict | None = None) -> dict:
    resp = await actors.call(persona, "POST", "/api/tickets", json=body or NEW_SERVICE)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def move(actors: Actors, persona: str, key: str, to: str, **extra) -> dict:
    return await actors.call(
        persona, "POST", f"/api/tickets/{key}/transition", json={"to": to, **extra}
    )


async def category_id(actors: Actors, name: str = "Delivered") -> str:
    cats = (await actors.call("contributor", "GET", "/api/resolution-categories")).json()
    return next(c["id"] for c in cats if c["name"] == name)


def event_types(ticket: dict) -> list[str]:
    return [a["type"] for a in ticket["activity"] if a["kind"] == "event"]


# --- create -------------------------------------------------------------------------------


async def test_create_ticket(actors):
    t = await open_ticket(actors)
    assert t["key"] == f"OPS-{t['number']}" and t["number"] >= 1001
    assert t["status"] == "new"
    assert t["priority"] == "P2"
    assert t["team"]["name"] == "Payments"
    assert t["requester"]["name"] == "Uma User"
    assert t["type"]["key"] == "new-service"
    assert t["fields"]["components"] == ["repo", "pipeline", "database"]  # form order
    assert t["form_version"] == 1
    assert event_types(t) == ["created"]
    assert t["permissions"]["transitions"] == []  # the requester can't triage


async def test_create_reports_field_errors(actors):
    body = {**NEW_SERVICE, "fields": {"service_name": "x", "components": ["database"]}}
    resp = await actors.call("user", "POST", "/api/tickets", json=body)
    assert resp.status_code == 422
    fields = resp.json()["detail"]["fields"]
    assert fields == {"purpose": "required", "environments": "required"}


async def test_unknown_type(actors):
    resp = await actors.call("user", "POST", "/api/tickets", json={**PROBLEM, "type": "nope"})
    assert resp.status_code == 422


# --- visibility ---------------------------------------------------------------------------


async def test_other_teams_cannot_see_a_ticket(actors):
    t = await open_ticket(actors)
    assert (await actors.call("user2", "GET", f"/api/tickets/{t['key']}")).status_code == 404
    listed = (await actors.call("user2", "GET", "/api/tickets")).json()
    assert listed["total"] == 0
    assert (await actors.call("contributor", "GET", f"/api/tickets/{t['key']}")).status_code == 200


async def test_teammates_see_each_others_tickets(actors):
    t = await open_ticket(actors)
    # an admin moves Dan into Payments; his token still says "Data", but a hand-set team wins
    teams = (await actors.call("admin", "GET", "/api/admin/teams")).json()
    payments = next(x["id"] for x in teams if x["name"] == "Payments")
    resp = await actors.call(
        "admin", "PATCH", f"/api/admin/users/{actors.ids['user2']}", json={"team_id": payments}
    )
    assert resp.json()["team_locked"] is True
    me = (await actors.call("user2", "GET", "/api/me")).json()
    assert me["team"] == "Payments"
    team_list = (await actors.call("user2", "GET", "/api/tickets?scope=team")).json()
    assert [x["key"] for x in team_list["items"]] == [t["key"]]
    # back to following the directory
    await actors.call(
        "admin", "PATCH", f"/api/admin/users/{actors.ids['user2']}", json={"team_auto": True}
    )
    assert (await actors.call("user2", "GET", "/api/me")).json()["team"] == "Data"


async def test_watchers_can_see_the_ticket(actors):
    t = await open_ticket(actors)
    resp = await actors.call(
        "user", "POST", f"/api/tickets/{t['key']}/watchers", json={"user_id": actors.ids["user2"]}
    )
    assert [w["name"] for w in resp.json()["watchers"]] == ["Dan Data"]
    dan = await actors.call("user2", "GET", f"/api/tickets/{t['key']}")
    assert dan.status_code == 200 and dan.json()["permissions"]["is_watching"] is True
    # Dan can't add others; he can remove himself
    other = await actors.call(
        "user2", "POST", f"/api/tickets/{t['key']}/watchers", json={"user_id": actors.ids["admin"]}
    )
    assert other.status_code == 403
    await actors.call("user2", "DELETE", f"/api/tickets/{t['key']}/watchers/{actors.ids['user2']}")
    assert (await actors.call("user2", "GET", f"/api/tickets/{t['key']}")).status_code == 404


async def test_internal_notes_are_hidden_from_users(actors):
    t = await open_ticket(actors)
    key = t["key"]
    await actors.call(
        "contributor",
        "POST",
        f"/api/tickets/{key}/comments",
        json={"body": "Looks like quota again", "internal": True},
    )
    await actors.call(
        "contributor", "POST", f"/api/tickets/{key}/comments", json={"body": "We're on it"}
    )
    user_view = (await actors.call("user", "GET", f"/api/tickets/{key}")).json()
    bodies = [a["body"] for a in user_view["activity"] if a["kind"] == "comment"]
    assert bodies == ["We're on it"]
    team_view = (await actors.call("contributor", "GET", f"/api/tickets/{key}")).json()
    assert len([a for a in team_view["activity"] if a["kind"] == "comment"]) == 2
    resp = await actors.call(
        "user", "POST", f"/api/tickets/{key}/comments", json={"body": "sneaky", "internal": True}
    )
    assert resp.status_code == 403


# --- the whole lifecycle (Phase 1 "done when") ---------------------------------------------


async def test_full_lifecycle(actors):
    t = await open_ticket(actors)
    key = t["key"]

    # a contributor takes it and starts work
    taken = await actors.call(
        "contributor",
        "POST",
        f"/api/tickets/{key}/assign",
        json={"assignee_id": actors.ids["contributor"]},
    )
    assert taken.json()["assignee"]["name"] == "Cole Contributor"
    assert taken.json()["first_response_at"] is not None
    t = (await move(actors, "contributor", key, "in_progress")).json()
    assert t["status"] == "in_progress"

    # they need an answer from the requester
    t = (
        await move(
            actors,
            "contributor",
            key,
            "waiting_on_user",
            comment="Which AWS account should the database live in?",
        )
    ).json()
    assert t["status"] == "waiting_on_user"

    # the requester answers, and the ticket goes back to the team by itself
    t = (
        await actors.call(
            "user",
            "POST",
            f"/api/tickets/{key}/comments",
            json={"body": "The payments-prod account."},
        )
    ).json()
    assert t["status"] == "in_progress"

    # resolving needs a category and a root cause
    bad = await move(actors, "contributor", key, "resolved")
    assert bad.status_code == 422
    assert set(bad.json()["detail"]["fields"]) == {"resolution_category_id", "root_cause"}
    t = (
        await move(
            actors,
            "contributor",
            key,
            "resolved",
            resolution_category_id=await category_id(actors),
            root_cause="New service onboarding",
            resolution_notes="Repo, pipeline and RDS are ready.",
        )
    ).json()
    assert t["status"] == "resolved" and t["resolved_at"]

    # the requester sees the resolution but not the internal root cause, and confirms
    mine = (await actors.call("user", "GET", f"/api/tickets/{key}")).json()
    assert mine["resolution"] == {
        "category": {"id": mine["resolution"]["category"]["id"], "name": "Delivered"},
        "notes": "Repo, pipeline and RDS are ready.",
        "root_cause": None,
    }
    assert "root_cause" not in event_types(mine)
    assert mine["permissions"]["transitions"] == ["closed", "in_progress"]
    t = (await move(actors, "user", key, "closed")).json()
    assert t["status"] == "closed" and t["closed_at"]

    # the team's timeline tells the whole story
    team_view = (await actors.call("contributor", "GET", f"/api/tickets/{key}")).json()
    assert team_view["resolution"]["root_cause"] == "New service onboarding"
    assert event_types(team_view) == [
        "created",
        "assigned",
        "status_changed",  # -> in_progress
        "status_changed",  # -> waiting_on_user
        "status_changed",  # -> in_progress (requester replied)
        "status_changed",  # -> resolved
        "root_cause",
        "status_changed",  # -> closed
    ]
    replied = [a for a in team_view["activity"] if (a.get("data") or {}).get("auto")]
    assert replied[0]["data"]["auto"] == "requester replied"


async def test_invalid_transitions(actors):
    t = await open_ticket(actors)
    assert (await move(actors, "user", t["key"], "triaged")).status_code == 409
    assert (await move(actors, "contributor", t["key"], "closed")).status_code == 409


async def test_in_progress_assigns_the_contributor(actors):
    t = await open_ticket(actors)
    t = (await move(actors, "contributor", t["key"], "in_progress")).json()
    assert t["assignee"]["name"] == "Cole Contributor"


async def test_reopen_by_requester_needs_a_reason(actors):
    t = await open_ticket(actors)
    key = t["key"]
    await move(
        actors,
        "contributor",
        key,
        "resolved",
        resolution_category_id=await category_id(actors, "Fixed"),
        root_cause="x",
    )
    assert (await move(actors, "user", key, "in_progress")).status_code == 422
    t = (await move(actors, "user", key, "in_progress", comment="Still failing")).json()
    assert t["status"] == "in_progress"
    assert t["resolution"] is None and t["resolved_at"] is None


async def test_reject_and_duplicate_need_details(actors):
    first = await open_ticket(actors)
    second = await open_ticket(actors, body=PROBLEM)
    assert (await move(actors, "contributor", second["key"], "rejected")).status_code == 422
    assert (
        await move(actors, "contributor", second["key"], "duplicate", duplicate_of="OPS-99999")
    ).status_code == 422
    t = (
        await move(actors, "contributor", second["key"], "duplicate", duplicate_of=first["key"])
    ).json()
    assert t["status"] == "duplicate" and t["duplicate_of"] == first["key"]


# --- assignment & editing -------------------------------------------------------------------


async def test_assignment_rules(actors):
    t = await open_ticket(actors)
    key, ids = t["key"], actors.ids

    async def assign(persona, assignee):
        return await actors.call(
            persona, "POST", f"/api/tickets/{key}/assign", json={"assignee_id": assignee}
        )

    assert (await assign("user", ids["user"])).status_code == 403
    assert (await assign("contributor", ids["admin"])).status_code == 403  # only themselves
    assert (await assign("admin", ids["user"])).status_code == 422  # not on the team
    assert (await assign("admin", ids["contributor"])).json()["assignee"][
        "name"
    ] == "Cole Contributor"
    assert (await assign("admin", ids["admin"])).status_code == 200
    assert (await assign("contributor", None)).status_code == 403  # not theirs to release
    assert (await assign("admin", None)).json()["assignee"] is None


async def test_priority_and_service_are_team_only(actors):
    service = (
        await actors.call("admin", "POST", "/api/admin/services", json={"name": "CI runners"})
    ).json()
    t = await open_ticket(actors, body=PROBLEM)
    key = t["key"]
    assert (
        await actors.call("user", "PATCH", f"/api/tickets/{key}", json={"priority": "P1"})
    ).status_code == 403
    t = (
        await actors.call(
            "contributor",
            "PATCH",
            f"/api/tickets/{key}",
            json={"priority": "P1", "service_id": service["id"]},
        )
    ).json()
    assert t["priority"] == "P1" and t["service"]["name"] == "CI runners"
    assert event_types(t)[-2:] == ["priority_changed", "service_changed"]


# --- list, search, counts -----------------------------------------------------------------


async def test_list_filters_and_search(actors):
    a = await open_ticket(actors)  # P2 new-service
    b = await open_ticket(actors, body={**PROBLEM, "priority": "P1"})
    c = await open_ticket(
        actors, "user2", body={**PROBLEM, "title": "Grafana dashboards are empty"}
    )
    await move(actors, "contributor", c["key"], "rejected", comment="Duplicate of an alert")

    async def keys(persona, query=""):
        page = (await actors.call(persona, "GET", f"/api/tickets{query}")).json()
        return [x["key"] for x in page["items"]]

    assert await keys("user") == [b["key"], a["key"]]  # newest first, only visible ones
    assert set(await keys("contributor")) == {a["key"], b["key"], c["key"]}
    assert await keys("contributor", "?status=open&sort=priority") == [b["key"], a["key"]]
    assert await keys("contributor", "?status=done") == [c["key"]]
    assert await keys("contributor", "?q=migration") == [b["key"]]
    assert await keys("contributor", "?q=grafana%20dashboards") == [c["key"]]
    assert await keys("contributor", f"?q={a['key'].lower()}") == [a["key"]]
    assert await keys("contributor", "?type=problem&priority=P1") == [b["key"]]
    assert await keys("user2", "?scope=mine") == [c["key"]]
    assert await keys("contributor", "?scope=unassigned&status=open") == [b["key"], a["key"]]

    counts = (await actors.call("user", "GET", "/api/tickets/counts")).json()
    assert counts["mine_open"] == 2 and counts["unassigned_open"] == 0
    team_counts = (await actors.call("contributor", "GET", "/api/tickets/counts")).json()
    assert team_counts["unassigned_open"] == 2


async def test_search_finds_text_that_looks_like_a_ticket_number(actors):
    node = await open_ticket(actors, body={**PROBLEM, "title": "Disk full on node-12"})
    gateway = await open_ticket(actors, body={**PROBLEM, "title": "Gateway returns 500"})
    number = node["number"]
    about = await open_ticket(actors, body={**PROBLEM, "title": f"Follow-up to {number}, 100% CPU"})

    async def search(q):
        page = await actors.call("contributor", "GET", "/api/tickets", params={"q": q})
        assert page.status_code == 200, page.text
        return [t["key"] for t in page.json()["items"]]

    assert await search("node-12") == [node["key"]]
    assert await search("disk full on node-12") == [node["key"]]
    assert await search("500") == [gateway["key"]]
    # part of a word, as while typing; % and _ are ordinary characters
    assert await search("gatew") == [gateway["key"]]
    assert await search("100%") == [about["key"]]
    assert await search("n_de") == []
    # a ticket's own number comes first, then tickets that mention it
    assert await search(str(number)) == [node["key"], about["key"]]
    assert await search(f"#{number}") == [node["key"], about["key"]]
    assert await search(f"ops-{number}") == [node["key"]]
    assert await search("²") == [] and await search("9" * 30) == []


@pytest.mark.parametrize(
    ("ref", "number"),
    [
        ("1042", 1042),
        (" ops-1042 ", 1042),
        ("#1042", 1042),
        ("node-12", None),
        ("OPS-", None),
        ("OPS-²", None),
        ("OPS-99999999999", None),
        ("disk full on node-12", None),
    ],
)
def test_ticket_refs(ref, number):
    assert parse_ticket_ref(ref, "OPS") == number


async def test_links_with_an_older_prefix_still_open(actors):
    t = await open_ticket(actors)
    assert (await actors.call("user", "GET", f"/api/tickets/OLD-{t['number']}")).status_code == 200
    for ref in ("OPS-99999999999", "OPS-²", "nonsense"):
        assert (await actors.call("user", "GET", f"/api/tickets/{ref}")).status_code == 404


async def test_a_jira_key_is_not_a_duplicate_ticket(actors):
    first = await open_ticket(actors)
    second = await open_ticket(actors)
    resp = await move(actors, "contributor", second["key"], "duplicate",
                      duplicate_of=f"SHOP-{first['number']}")  # fmt: skip
    assert resp.status_code == 422


async def test_titles_are_one_line(actors):
    t = await open_ticket(actors, body={**PROBLEM, "title": "  Deploys\nhang \t at migrations "})
    assert t["title"] == "Deploys hang at migrations"
    blank = await actors.call("user", "POST", "/api/tickets", json={**PROBLEM, "title": "    "})
    assert blank.status_code == 422


async def test_values_postgres_refuses_are_a_422(actors):
    """They were a server error."""
    nul = await actors.call("user", "POST", "/api/tickets", json={**PROBLEM, "title": "a\0b c"})
    search = await actors.call("user", "GET", "/api/tickets", params={"q": "a\0b"})
    page = await actors.call("user", "GET", "/api/tickets", params={"page": 10**18})
    assert [nul.status_code, search.status_code, page.status_code] == [422, 422, 422]
    assert "can't be used" in nul.json()["detail"]


# --- attachments ----------------------------------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


async def test_attachments(actors):
    t = await open_ticket(actors)
    key = t["key"]
    resp = await actors.call(
        "user",
        "POST",
        f"/api/tickets/{key}/attachments",
        files={"file": ("screen shot.png", PNG, "image/png")},
    )
    assert resp.status_code == 201, resp.text
    attachment = resp.json()["attachments"][0]
    assert attachment["filename"] == "screen shot.png" and attachment["size"] == len(PNG)
    assert event_types(resp.json())[-1] == "attachment_added"

    download = await actors.call("contributor", "GET", f"/api/attachments/{attachment['id']}")
    assert download.content == PNG
    assert download.headers["content-type"] == "image/png"
    assert download.headers["content-disposition"].startswith("attachment;")
    inline = await actors.call("user", "GET", f"/api/attachments/{attachment['id']}?inline=true")
    assert inline.headers["content-disposition"].startswith("inline;")
    assert (
        await actors.call("user2", "GET", f"/api/attachments/{attachment['id']}")
    ).status_code == 404


@pytest.mark.parametrize(
    ("name", "data", "status"),
    [("tool.exe", b"MZ", 415), ("page.html", b"<script>", 415), ("empty.log", b"", 422)],
)
async def test_rejected_uploads(actors, name, data, status):
    t = await open_ticket(actors)
    resp = await actors.call(
        "user",
        "POST",
        f"/api/tickets/{t['key']}/attachments",
        files={"file": (name, data, "application/octet-stream")},
    )
    assert resp.status_code == status


async def test_upload_size_limit(app_factory):
    from httpx import ASGITransport, AsyncClient

    app = app_factory(max_attachment_mb=1)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        actors = await Actors(client).ready("user")
        t = await open_ticket(actors)
        resp = await actors.call(
            "user",
            "POST",
            f"/api/tickets/{t['key']}/attachments",
            files={"file": ("big.log", b"x" * (1024 * 1024 + 1), "text/plain")},
        )
    assert resp.status_code == 413
