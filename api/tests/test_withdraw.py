"""The person who opened a ticket closes it because they no longer need help."""

from tests.test_notifications import inbox
from tests.test_tickets import PROBLEM, move, open_ticket


async def test_withdrawing_a_ticket(actors):
    key = (await open_ticket(actors, body=PROBLEM))["key"]
    await move(actors, "contributor", key, "in_progress")
    await move(actors, "contributor", key, "waiting_on_user", comment="Which cluster?")
    ticket = (await actors.call("user", "GET", f"/api/tickets/{key}")).json()
    assert ticket["permissions"]["transitions"] == ["closed"]

    resp = await move(actors, "user", key, "closed", comment="Never mind, it works again")
    assert resp.status_code == 200, resp.text
    t = resp.json()
    assert t["status"] == "closed" and t["closed_at"] and t["resolved_at"] is None
    last = [a for a in t["activity"] if a["kind"] == "event"][-1]
    assert last["data"] == {"from": "waiting_on_user", "to": "closed", "withdrawn": True}
    assert t["sla_detail"]["resolution"]["state"] == "stopped" and not t["sla_detail"]["paused"]
    bell = (await inbox(actors, "contributor"))["items"][0]  # the assignee hears why
    assert bell["title"] == f"{key} was withdrawn"
    assert bell["body"].endswith("Uma User: Never mind, it works again")
    # nothing was solved, so there's nothing to learn from it
    redraft = await actors.call("contributor", "POST", f"/api/tickets/{key}/kb/redraft")
    assert redraft.status_code == 409

    t = (await move(actors, "contributor", key, "in_progress")).json()  # the team can reopen it
    assert t["status"] == "in_progress" and t["closed_at"] is None


async def test_only_the_requester_can_withdraw(actors):
    key = (await open_ticket(actors, body=PROBLEM))["key"]
    watch = await actors.call("user", "POST", f"/api/tickets/{key}/watchers",
                              json={"user_id": str(actors.ids["user2"])})  # fmt: skip
    assert watch.status_code == 200, watch.text
    for persona in ("user2", "contributor", "admin"):
        assert (await move(actors, persona, key, "closed")).status_code == 409
    # someone on the team can withdraw their own ticket, on top of the team's usual moves
    own = await open_ticket(actors, "contributor", PROBLEM)
    assert {"in_progress", "resolved", "closed"} <= set(own["permissions"]["transitions"])
    assert (await move(actors, "contributor", own["key"], "closed")).status_code == 200
