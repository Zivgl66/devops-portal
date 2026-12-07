"""Jira Data Center integration, against the fake Jira server (scripts/fake_jira.py)."""

from datetime import UTC, datetime

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.services.jira import JiraClient, normalize_key
from app.worker import sync_jira
from scripts import fake_jira
from tests.conftest import Actors, make_settings
from tests.test_tickets import NEW_SERVICE, open_ticket

JIRA = {"jira_base_url": "http://jira.test", "jira_token": "pat-123", "jira_default_project": "OPS"}


@pytest.fixture
def jira_client() -> JiraClient:
    fake_jira.issues.clear()
    fake_jira._counters.clear()
    http = httpx.AsyncClient(transport=ASGITransport(app=fake_jira.app))
    return JiraClient(make_settings(**JIRA), http=http)


@pytest.fixture
async def jactors(app_factory, jira_client):
    app = app_factory(**JIRA)
    app.state.jira = jira_client
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield await Actors(c).ready("admin", "contributor", "user")


def test_normalize_key():
    assert normalize_key(" ops-12 ") == "OPS-12"
    assert normalize_key("https://jira.example.internal/browse/PLAT-7") == "PLAT-7"
    assert normalize_key("not a key") is None


async def test_create_issue_from_ticket(jactors):
    t = await open_ticket(jactors)
    assert t["jira"] is None
    assert t["jira_defaults"] is None  # the requester doesn't see Jira at all
    team = (await jactors.call("contributor", "GET", f"/api/tickets/{t['key']}")).json()
    assert team["jira_defaults"] == {"project": "OPS", "issue_type": "Task"}

    resp = await jactors.call("contributor", "POST", f"/api/tickets/{t['key']}/jira",
                              json={"project": "ops", "issue_type": "Task"})  # fmt: skip
    assert resp.status_code == 200, resp.text
    jira = resp.json()["jira"]
    assert jira["key"] == "OPS-1" and jira["status"] == "To Do"
    assert jira["url"] == "http://jira.test/browse/OPS-1"

    issue = fake_jira.issues["OPS-1"]
    assert issue["summary"] == f"[{t['key']}] {NEW_SERVICE['title']}"
    assert "*Service name:* payments-gateway" in issue["description"]
    assert f"http://localhost:3030/tickets/{t['key']}" in issue["description"]

    again = await jactors.call("contributor", "POST", f"/api/tickets/{t['key']}/jira",
                               json={"project": "OPS", "issue_type": "Task"})  # fmt: skip
    assert again.status_code == 409
    user_view = (await jactors.call("user", "GET", f"/api/tickets/{t['key']}")).json()
    assert user_view["jira"] is None
    assert "jira_linked" not in [a["type"] for a in user_view["activity"]]


async def test_jira_errors_are_reported(jactors):
    t = await open_ticket(jactors)
    resp = await jactors.call("contributor", "POST", f"/api/tickets/{t['key']}/jira",
                              json={"project": "NOPE", "issue_type": "Task"})  # fmt: skip
    assert resp.status_code == 502
    assert "project 'NOPE' does not exist" in resp.json()["detail"]
    resp = await jactors.call("user", "POST", f"/api/tickets/{t['key']}/jira",
                              json={"project": "OPS", "issue_type": "Task"})  # fmt: skip
    assert resp.status_code == 403


async def test_link_existing_issue_and_sync(jactors, jira_client, db):
    existing = (await fake_jira.seed_issue({"project": "PLAT", "summary": "Quota work"}))["key"]
    t = await open_ticket(jactors)
    key = t["key"]
    bad = await jactors.call("contributor", "POST", f"/api/tickets/{key}/jira/link",
                             json={"key": "PLAT-999"})  # fmt: skip
    assert bad.status_code == 422
    linked = await jactors.call("contributor", "POST", f"/api/tickets/{key}/jira/link",
                                json={"key": f"http://jira/browse/{existing}"})  # fmt: skip
    assert linked.json()["jira"]["key"] == existing

    await fake_jira.set_status(existing, {"status": "In Progress", "assignee": "Pat Platform"})
    later = datetime.now(UTC).replace(year=datetime.now(UTC).year + 1)
    async with db() as session:
        assert await sync_jira(session, make_settings(**JIRA), jira_client, later) == 1
    team = (await jactors.call("contributor", "GET", f"/api/tickets/{key}")).json()
    assert team["jira"]["status"] == "In Progress"
    assert team["jira"]["status_category"] == "indeterminate"
    assert team["jira"]["assignee"] == "Pat Platform"
    change = [a for a in team["activity"] if a.get("type") == "jira_status_changed"][0]
    assert change["data"] == {"key": existing, "from": "To Do", "to": "In Progress"}

    await fake_jira.set_status(existing, {"status": "Done"})
    refreshed = await jactors.call("contributor", "POST", f"/api/tickets/{key}/jira/refresh")
    assert refreshed.json()["jira"]["status_category"] == "done"

    unlinked = await jactors.call("contributor", "DELETE", f"/api/tickets/{key}/jira")
    assert unlinked.json()["jira"] is None


async def test_jira_not_configured(actors):
    t = await open_ticket(actors)
    assert t["jira_defaults"] is None
    resp = await actors.call("contributor", "POST", f"/api/tickets/{t['key']}/jira",
                             json={"project": "OPS", "issue_type": "Task"})  # fmt: skip
    assert resp.status_code == 409
    assert (await actors.call("contributor", "GET", "/api/me")).json()["features"]["jira"] is False


async def test_per_type_jira_defaults(jactors):
    types = (await jactors.call("admin", "GET", "/api/admin/ticket-types")).json()
    ns = next(t for t in types if t["key"] == "new-service")
    await jactors.call("admin", "PATCH", f"/api/admin/ticket-types/{ns['id']}",
                       json={"jira_project_key": "PLAT", "jira_issue_type": "Story"})  # fmt: skip
    t = await open_ticket(jactors)
    team = (await jactors.call("contributor", "GET", f"/api/tickets/{t['key']}")).json()
    assert team["jira_defaults"] == {"project": "PLAT", "issue_type": "Story"}
