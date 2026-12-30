import uuid

from app.services.users import team_id_for
from tests.test_tickets import PROBLEM, open_ticket

DB_FORM = {
    "fields": [
        {"key": "engine", "label": "Engine", "type": "select", "required": True,
         "options": [{"value": "pg", "label": "PostgreSQL"}, {"value": "mysql", "label": "MySQL"}]},
        {"key": "size_gb", "label": "Size (GB)", "type": "number"},
    ]
}  # fmt: skip


async def test_admin_endpoints_are_admin_only(actors):
    for url in ("/api/admin/ticket-types", "/api/admin/services", "/api/admin/teams"):
        assert (await actors.call("contributor", "GET", url)).status_code == 403
        assert (await actors.call("user", "GET", url)).status_code == 403


async def test_create_ticket_type_and_use_it(actors):
    resp = await actors.call(
        "admin",
        "POST",
        "/api/admin/ticket-types",
        json={"key": "database", "name": "Database request", "icon": "database",
              "color": "violet", "form": DB_FORM},
    )  # fmt: skip
    assert resp.status_code == 201, resp.text
    assert resp.json()["form_version"] == 1
    dup = await actors.call(
        "admin", "POST", "/api/admin/ticket-types",
        json={"key": "database", "name": "Again", "form": DB_FORM},
    )  # fmt: skip
    assert dup.status_code == 409

    types = (await actors.call("user", "GET", "/api/ticket-types")).json()
    assert types[-1]["key"] == "database"
    ticket = await open_ticket(
        actors, body={"type": "database", "title": "Need a db", "fields": {"engine": "pg"}}
    )
    assert ticket["fields"] == {"engine": "pg"}


async def test_invalid_form_is_rejected(actors):
    resp = await actors.call(
        "admin", "POST", "/api/admin/ticket-types",
        json={"key": "broken", "name": "Broken",
              "form": {"fields": [{"key": "a", "label": "A", "type": "select"}]}},
    )  # fmt: skip
    assert resp.status_code == 422


async def test_new_form_version_keeps_old_tickets_intact(actors):
    types = (await actors.call("admin", "GET", "/api/admin/ticket-types")).json()
    problem = next(t for t in types if t["key"] == "problem")
    old_ticket = await open_ticket(actors, body=PROBLEM)

    fields = problem["fields"] + [{"key": "region", "label": "Region", "type": "text",
                                   "required": True}]  # fmt: skip
    url = f"/api/admin/ticket-types/{problem['id']}/form"
    saved = (await actors.call("admin", "PUT", url, json={"fields": fields})).json()
    assert saved["form_version"] == 2
    assert [v["version"] for v in saved["versions"]] == [2, 1]
    # saving the same form again doesn't make a version 3
    again = (await actors.call("admin", "PUT", url, json={"fields": fields})).json()
    assert again["form_version"] == 2

    # new tickets must fill the new field; the old one still renders with its own form
    resp = await actors.call("user", "POST", "/api/tickets", json=PROBLEM)
    assert resp.json()["detail"]["fields"] == {"region": "required"}
    old = (await actors.call("user", "GET", f"/api/tickets/{old_ticket['key']}")).json()
    assert old["form_version"] == 1
    assert "region" not in [f["key"] for f in old["form"]]


async def test_deactivated_type_is_hidden(actors):
    types = (await actors.call("admin", "GET", "/api/admin/ticket-types")).json()
    bug = next(t for t in types if t["key"] == "bug")
    await actors.call("admin", "PATCH", f"/api/admin/ticket-types/{bug['id']}",
                      json={"is_active": False})  # fmt: skip
    visible = [t["key"] for t in (await actors.call("user", "GET", "/api/ticket-types")).json()]
    assert "bug" not in visible
    resp = await actors.call("user", "POST", "/api/tickets",
                             json={"type": "bug", "title": "x" * 5})  # fmt: skip
    assert resp.status_code == 422


async def test_default_assignee(actors):
    types = (await actors.call("admin", "GET", "/api/admin/ticket-types")).json()
    problem = next(t for t in types if t["key"] == "problem")
    url = f"/api/admin/ticket-types/{problem['id']}"
    bad = await actors.call("admin", "PATCH", url, json={"default_assignee_id": actors.ids["user"]})
    assert bad.status_code == 422
    ok = await actors.call(
        "admin", "PATCH", url, json={"default_assignee_id": actors.ids["contributor"]}
    )
    assert ok.json()["default_assignee"]["name"] == "Cole Contributor"

    ticket = await open_ticket(actors, body=PROBLEM)
    assert ticket["assignee"]["name"] == "Cole Contributor"
    assert [a["type"] for a in ticket["activity"]] == ["created", "assigned"]

    cleared = await actors.call("admin", "PATCH", url, json={"default_assignee_id": None})
    assert cleared.json()["default_assignee"] is None


async def test_services(actors):
    created = await actors.call(
        "admin", "POST", "/api/admin/services", json={"name": "Jenkins", "description": "CI"}
    )
    assert created.status_code == 201
    service = created.json()
    assert (await actors.call("admin", "POST", "/api/admin/services",
                              json={"name": "Jenkins"})).status_code == 409  # fmt: skip
    listed = (await actors.call("user", "GET", "/api/services")).json()
    assert [s["name"] for s in listed] == ["Jenkins"]

    await actors.call("admin", "PATCH", f"/api/admin/services/{service['id']}",
                      json={"is_active": False})  # fmt: skip
    assert (await actors.call("user", "GET", "/api/services")).json() == []
    resp = await actors.call("user", "POST", "/api/tickets",
                             json={**PROBLEM, "service_id": service["id"]})  # fmt: skip
    assert resp.status_code == 422


async def test_resolution_categories(actors):
    created = await actors.call(
        "admin", "POST", "/api/admin/resolution-categories", json={"name": "Capacity added"}
    )
    assert created.status_code == 201
    category = created.json()
    names = [
        c["name"] for c in (await actors.call("user", "GET", "/api/resolution-categories")).json()
    ]
    assert "Capacity added" in names and "Fixed" in names
    await actors.call("admin", "PATCH", f"/api/admin/resolution-categories/{category['id']}",
                      json={"is_active": False})  # fmt: skip
    names = [
        c["name"] for c in (await actors.call("user", "GET", "/api/resolution-categories")).json()
    ]
    assert "Capacity added" not in names


async def test_teams(actors):
    created = await actors.call("admin", "POST", "/api/admin/teams", json={"name": "Mobile"})
    assert created.status_code == 201
    assert (await actors.call("admin", "POST", "/api/admin/teams",
                              json={"name": "Payments"})).status_code == 409  # fmt: skip
    teams = {
        t["name"]: t["members"]
        for t in (await actors.call("admin", "GET", "/api/admin/teams")).json()
    }
    assert teams["Payments"] == 1 and teams["Mobile"] == 0
    renamed = await actors.call("admin", "PATCH", f"/api/admin/teams/{created.json()['id']}",
                                json={"name": "Mobile apps"})  # fmt: skip
    assert renamed.json()["name"] == "Mobile apps"


async def teams_of(actors) -> dict[str, dict]:
    return {t["name"]: t for t in (await actors.call("admin", "GET", "/api/admin/teams")).json()}


async def team_tickets(actors, persona: str) -> set[str]:
    page = (await actors.call(persona, "GET", "/api/tickets?scope=team")).json()
    return {t["key"] for t in page["items"]}


async def test_a_renamed_team_keeps_its_people(actors):
    """The next directory sync brought the old name back: people moved to a new, empty team and
    no longer saw their team's tickets."""
    ticket = await open_ticket(actors, body=PROBLEM)  # by Uma, of the Payments department
    payments = (await teams_of(actors))["Payments"]
    assert payments["departments"] == ["Payments"]
    renamed = await actors.call("admin", "PATCH", f"/api/admin/teams/{payments['id']}",
                                json={"name": "Payments & Billing"})  # fmt: skip
    assert renamed.json()["departments"] == ["Payments"]

    assert (await actors.call("user", "GET", "/api/me")).json()["team"] == "Payments & Billing"
    assert await team_tickets(actors, "user") == {ticket["key"]}
    teams = await teams_of(actors)
    assert "Payments" not in teams and teams["Payments & Billing"]["members"] == 1


async def test_a_department_joins_the_team_with_its_name(actors, db):
    made = await actors.call("admin", "POST", "/api/admin/teams", json={"name": "SRE"})
    assert made.json()["departments"] == []
    async with db() as session:  # someone from SRE signs in for the first time
        assert str(await team_id_for(session, "SRE")) == made.json()["id"]
        await session.commit()
    assert (await teams_of(actors))["SRE"]["departments"] == ["SRE"]


async def test_a_new_team_does_not_take_over_a_renamed_teams_department(actors):
    data = (await teams_of(actors))["Data"]
    await actors.call("admin", "PATCH", f"/api/admin/teams/{data['id']}", json={"name": "BI"})
    # Dan's department is linked to BI, so a new team called Data doesn't take him over
    await actors.call("admin", "POST", "/api/admin/teams", json={"name": "Data"})
    assert (await actors.call("user2", "GET", "/api/me")).json()["team"] == "BI"
    teams = await teams_of(actors)
    assert teams["Data"]["departments"] == [] and teams["BI"]["departments"] == ["Data"]


async def test_merge_teams(actors):
    uma = await open_ticket(actors, body=PROBLEM)
    dan = await open_ticket(actors, "user2", body=PROBLEM)
    teams = await teams_of(actors)
    data, payments = teams["Data"]["id"], teams["Payments"]["id"]
    service = await actors.call("admin", "POST", "/api/admin/services",
                                json={"name": "Warehouse", "owner_team_id": data})  # fmt: skip
    # an admin picked Data by hand for Cole: that choice moves along, and stays a hand-made one
    await actors.call("admin", "PATCH", f"/api/admin/users/{actors.ids['contributor']}",
                      json={"team_id": data})  # fmt: skip

    url = f"/api/admin/teams/{data}/merge"
    assert (await actors.call("contributor", "POST", url, json={"into": payments})).is_error
    assert (await actors.call("admin", "POST", url, json={"into": data})).status_code == 422
    unknown = {"into": str(uuid.uuid4())}
    assert (await actors.call("admin", "POST", url, json=unknown)).status_code == 404
    merged = await actors.call("admin", "POST", url, json={"into": payments})
    assert merged.status_code == 200, merged.text
    assert merged.json()["members"] == 3
    assert merged.json()["departments"] == ["Data", "Payments"]

    # Dan's next request doesn't bring Data back, and both now see each other's tickets
    assert (await actors.call("user2", "GET", "/api/me")).json()["team"] == "Payments"
    assert "Data" not in await teams_of(actors)
    for persona in ("user", "user2"):
        assert await team_tickets(actors, persona) == {uma["key"], dan["key"]}
    services = (await actors.call("admin", "GET", "/api/admin/services")).json()
    owner = next(s["owner_team"] for s in services if s["id"] == service.json()["id"])
    assert owner["name"] == "Payments"
    people = (await actors.call("admin", "GET", "/api/admin/users?q=cole")).json()["items"]
    assert people[0]["team"]["name"] == "Payments" and people[0]["team_locked"]


async def test_admin_cannot_deactivate_themselves(actors):
    resp = await actors.call("admin", "PATCH", f"/api/admin/users/{actors.ids['admin']}",
                             json={"is_active": False})  # fmt: skip
    assert resp.status_code == 422


async def test_deactivated_user_is_locked_out(actors):
    await actors.call("admin", "PATCH", f"/api/admin/users/{actors.ids['user2']}",
                      json={"is_active": False})  # fmt: skip
    assert (await actors.call("user2", "GET", "/api/me")).status_code == 403


async def test_user_search(actors):
    team = (await actors.call("user", "GET", "/api/users?role=team")).json()
    assert {u["name"] for u in team} == {"Ada Admin", "Cole Contributor"}
    found = (await actors.call("user", "GET", "/api/users?q=dan")).json()
    assert [u["name"] for u in found] == ["Dan Data"]
