"""Changes the agent proposes (PRs, Jenkins runs): proposal, approval, rejection, undo, the
allowlists, approval modes and caps, against scripts/fake_ops.py. Nothing ever merges."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app.models import AgentAction
from scripts import fake_ops
from tests.test_adapters import TRANSPORTS, add_connector, mapped_ticket, run, step

OPS = "http://fake-ops"
BB_INFRA = {"bitbucket": {"project": "SHOP", "repo": "checkout-api"}}
AZ_INFRA = {"azure_devops": {"project": "Shop", "repo": "checkout-api"}}


def bitbucket(**extra) -> dict:
    return {"base_url": f"{OPS}/bitbucket", "allow_writes": True,
            "write_repos": [{"match": "SHOP/*"}], **extra}  # fmt: skip


def azure(**extra) -> dict:
    return {"collection_url": f"{OPS}/azure_devops/tfs", "allow_writes": True,
            "write_repos": [{"match": "Shop/checkout-*"}], **extra}  # fmt: skip


def jenkins(**extra) -> dict:
    return {"base_url": f"{OPS}/jenkins", "allow_writes": True, "trigger_jobs": [
        {"job": "shop/checkout-api/*", "parameters": {"ENV": ["staging", "production"]}}],
        **extra}  # fmt: skip


@pytest.fixture(autouse=True)
def _fresh_fakes():
    fake_ops.reset()
    yield
    assert not [c for c in fake_ops.STATE["calls"] if c[1] == "MERGE"], "something merged"


@pytest.fixture
def wired(env):
    actors, app = env
    app.state.agent_transports = TRANSPORTS  # approvals run in the API process
    return actors, app


async def act(actors, action_id: str, verb: str, role: str = "contributor"):
    return await actors.call(role, "POST", f"/api/agent/actions/{action_id}/{verb}")


# --- Bitbucket --------------------------------------------------------------------------------


async def test_bitbucket_pr_is_proposed_approved_and_undone(wired, db):
    actors, app = wired
    await add_connector(actors, "bitbucket", bitbucket(), {"token": "t0k"})
    key = await mapped_ticket(actors, BB_INFRA)
    result = await run(app, db, actors, key)

    # the agent read the file, then proposed; nothing was written yet
    assert "deploy/values.yaml" in step(result, "bitbucket_get_file")["output"]
    proposed = step(result, "bitbucket_open_pr")
    assert proposed["output"].startswith("Proposed change #1: Open a pull request in SHOP/")
    assert "has NOT been made" in proposed["output"]
    assert fake_ops.STATE["calls"] == []
    assert "Proposed change #1" in result["result"]
    [action] = result["actions"]
    assert action["status"] == "proposed" and action["approval_mode"] == "required"
    assert action["target"] == "SHOP/checkout-api"
    branch = action["payload"]["branch"]
    assert branch.startswith(f"portal-agent/{key.lower()}-")
    assert "PAYMENTS_API_URL" in action["payload"]["changes"][0]["content"]
    assert f"for {key}" in action["payload"]["description"]

    # requesters can't decide; contributors can
    assert (await act(actors, action["id"], "approve", role="user")).status_code == 403
    resp = await act(actors, action["id"], "approve")
    assert resp.status_code == 200, resp.text
    done = resp.json()["runs"][0]["actions"][0]
    assert done["status"] == "done" and done["decided_by"] and done["can_undo"]
    assert done["result"]["pr_url"].endswith("/projects/SHOP/repos/checkout-api/pull-requests/1")
    branches = fake_ops.STATE["bb_branches"]
    assert "PAYMENTS_API_URL" in branches[branch]["files"]["deploy/values.yaml"]
    assert "PAYMENTS_API_URL" not in branches["main"]["files"]["deploy/values.yaml"]
    pr = fake_ops.STATE["bb_prs"][1]
    assert pr["fromRef"]["id"] == f"refs/heads/{branch}" and pr["toRef"]["id"] == "refs/heads/main"
    assert (await act(actors, action["id"], "approve")).status_code == 409  # only once

    resp = await act(actors, action["id"], "undo")
    assert resp.status_code == 200, resp.text
    undone = resp.json()["runs"][0]["actions"][0]
    assert undone["status"] == "undone" and "declined pull request #1" in undone["result"]["undo"]
    assert pr["state"] == "DECLINED" and branch not in branches

    events = (await actors.call("contributor", "GET", f"/api/tickets/{key}")).json()["activity"]
    statuses = [e["data"]["status"] for e in events if e.get("type") == "agent_action"]
    assert statuses == ["proposed", "done", "undone"]


async def test_rejected_and_expired_proposals_never_run(wired, db):
    actors, app = wired
    await add_connector(actors, "bitbucket", bitbucket(), {"token": "t0k"})
    key = await mapped_ticket(actors, BB_INFRA)
    action = (await run(app, db, actors, key))["actions"][0]
    resp = await act(actors, action["id"], "reject")
    assert resp.json()["runs"][0]["actions"][0]["status"] == "rejected"
    assert (await act(actors, action["id"], "approve")).status_code == 409

    key = await mapped_ticket(actors, BB_INFRA, title="Checkout is down again")
    action = (await run(app, db, actors, key))["actions"][0]
    async with db() as s:
        await s.execute(update(AgentAction).values(
            created_at=datetime.now(UTC) - timedelta(hours=25)))  # fmt: skip
        await s.commit()
    assert (await actors.call("contributor", "GET", f"/api/tickets/{key}/agent")).json()[
        "runs"][0]["actions"][0]["status"] == "expired"  # fmt: skip
    resp = await act(actors, action["id"], "approve")
    assert resp.status_code == 409 and "expired" in resp.text
    assert fake_ops.STATE["calls"] == []


async def test_approval_respects_the_kill_switch_and_connector_changes(wired, db):
    actors, app = wired
    await add_connector(actors, "bitbucket", bitbucket(), {"token": "t0k"})
    key = await mapped_ticket(actors, BB_INFRA)
    action = (await run(app, db, actors, key))["actions"][0]
    await actors.call("admin", "PUT", "/api/admin/agent", json={"enabled": False})
    resp = await act(actors, action["id"], "approve")
    assert resp.status_code == 409 and "switched off" in resp.text
    await actors.call("admin", "PUT", "/api/admin/agent", json={"enabled": True})
    # an admin turned writes off after the proposal: approving no longer runs it
    resp = await actors.call("admin", "PUT", "/api/admin/connectors/bitbucket", json={
        "name": "bitbucket", "type": "bitbucket", "enabled": True,
        "config": bitbucket(allow_writes=False), "secrets": {}})  # fmt: skip
    assert resp.status_code == 200, resp.text
    resp = await act(actors, action["id"], "approve")
    assert resp.status_code == 409 and "no longer allows changes" in resp.text
    assert fake_ops.STATE["calls"] == []


async def test_without_allow_writes_the_tools_are_not_offered(wired, db):
    actors, app = wired
    await add_connector(actors, "bitbucket", bitbucket(allow_writes=False), {"token": "t0k"})
    key = await mapped_ticket(actors, BB_INFRA)
    result = await run(app, db, actors, key)
    tools = [s["tool"] for s in result["steps"] if s["kind"] == "tool_call"]
    assert "bitbucket_get_file" not in tools  # the fake only reads the file to change it
    assert "bitbucket_open_pr" not in tools and result["actions"] == []


async def test_write_allowlist_auto_mode_and_caps(wired, db):
    actors, app = wired
    # not in write_repos: the proposal itself is refused
    await add_connector(actors, "bitbucket", bitbucket(write_repos=[{"match": "BILLING/*"}]),
                        {"token": "t0k"})  # fmt: skip
    key = await mapped_ticket(actors, BB_INFRA)
    s = step(await run(app, db, actors, key), "bitbucket_open_pr")
    assert s["is_error"] and "write allowlist (BILLING/*)" in s["output"]

    # a rule with approval_mode auto runs at once (still on its own branch, still no merge)
    auto = bitbucket(write_repos=[{"match": "SHOP/*", "approval_mode": "auto"}])
    resp = await actors.call("admin", "PUT", "/api/admin/connectors/bitbucket", json={
        "name": "bitbucket", "type": "bitbucket", "enabled": True, "secrets": {},
        "config": auto})  # fmt: skip
    assert resp.status_code == 200, resp.text
    key = await mapped_ticket(actors, BB_INFRA, title="Checkout is down (auto)")
    result = await run(app, db, actors, key)
    assert "was made (this connector runs changes without approval)" in step(
        result, "bitbucket_open_pr")["output"]  # fmt: skip
    assert result["actions"][0]["status"] == "done" and result["actions"][0]["decided_by"] is None
    assert fake_ops.STATE["bb_prs"][1]["state"] == "OPEN"

    # the hourly cap
    app.state.settings.agent_max_actions_per_hour = 1
    key = await mapped_ticket(actors, BB_INFRA, title="Checkout is down (capped)")
    s = step(await run(app, db, actors, key), "bitbucket_open_pr")
    assert s["is_error"] and "too many changes in the last hour" in s["output"]


# --- Azure DevOps Server 2019 -----------------------------------------------------------------


async def test_azure_devops_pr_on_server_2019(wired, db):
    actors, app = wired
    await add_connector(actors, "azure_devops", azure(), {"pat": "p4t"}, name="tfs")
    key = await mapped_ticket(actors, AZ_INFRA)
    result = await run(app, db, actors, key)
    action = result["actions"][0]
    assert action["target"] == "Shop/checkout-api" and action["status"] == "proposed"
    resp = await act(actors, action["id"], "approve")
    assert resp.status_code == 200, resp.text
    done = resp.json()["runs"][0]["actions"][0]
    assert done["status"] == "done", done["error"]
    assert done["result"]["pr_url"].endswith("/tfs/Shop/_git/checkout-api/pullrequest/100")
    branch = done["result"]["branch"]
    files = fake_ops.STATE["az_branches"][branch]["files"]
    assert "PAYMENTS_API_URL" in files["deploy/values.yaml"]
    assert fake_ops.STATE["az_prs"][100]["targetRefName"] == "refs/heads/main"

    resp = await act(actors, action["id"], "undo")
    assert "abandoned pull request 100" in resp.json()["runs"][0]["actions"][0]["result"]["undo"]
    assert fake_ops.STATE["az_prs"][100]["status"] == "abandoned"
    assert branch not in fake_ops.STATE["az_branches"]


async def test_azure_devops_connection_test_and_api_version():
    from tests.test_adapters import check

    ok, message = await check("azure_devops", azure(), {"pat": "p"})
    assert ok and "Azure DevOps (api 5.1): 2 projects; changes allowed" in message
    ok, message = await check("bitbucket", bitbucket(), {"token": "t"})
    assert ok and "Bitbucket 8.19.1; 2 repositories visible" in message
    ok, message = await check("bitbucket", bitbucket(), {"token": "forbidden"})
    assert not ok and "not allowed (403)" in message


# --- Jenkins runs -------------------------------------------------------------------------------


async def test_jenkins_trigger_with_allowed_parameters(wired, db):
    actors, app = wired
    await add_connector(actors, "jenkins", jenkins(), {"user": "u", "api_token": "t"})
    key = await mapped_ticket(actors, {"jenkins": {"job": "shop/checkout-api/main"}},
                              title="Please redeploy checkout-api to staging")  # fmt: skip
    result = await run(app, db, actors, key)
    action = result["actions"][0]
    assert action["summary"] == "Run Jenkins job shop/checkout-api/main with ENV=staging"
    assert fake_ops.STATE["queue"] == {}
    resp = await act(actors, action["id"], "approve")
    done = resp.json()["runs"][0]["actions"][0]
    assert done["status"] == "done" and done["result"]["queue_id"] == 500
    assert fake_ops.STATE["queue"][500]["parameters"] == {"ENV": "staging"}
    resp = await act(actors, action["id"], "undo")
    assert "cancelled queued run 500" in resp.json()["runs"][0]["actions"][0]["result"]["undo"]
    assert fake_ops.STATE["queue"][500]["cancelled"]


@pytest.mark.parametrize(
    ("args", "message"),
    [({"parameters": {"ENV": "dev"}}, "ENV='dev' is not allowed"),
     ({"parameters": {"BRANCH": "x"}}, "parameter 'BRANCH' is not allowed"),
     ({"job": "platform/nuke-everything"}, "not in this connector's trigger allowlist"),
     ({"job": "../../script"}, "invalid job path")],
)  # fmt: skip
async def test_jenkins_trigger_refusals(args, message):
    from tests.test_adapters import call, tool_ctx

    ctx = tool_ctx("jenkins", jenkins(), {}, {"jenkins": {"job": "shop/checkout-api/main"}})
    from app.agent.core import ToolError

    with pytest.raises(ToolError, match=message.replace("(", r"\(").replace("'", "'")):
        await call(ctx, "jenkins_trigger", args)


# --- what a proposal may contain ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "message"),
    [([], "non-empty list"),
     ([{"path": "../etc/passwd", "content": "x"}], "invalid file path"),
     ([{"path": "/abs", "content": "x"}], "invalid file path"),
     ([{"path": ".git/config", "content": "x"}], "invalid file path"),
     ([{"path": "a.txt", "content": 1}], "whole new file as text"),
     ([{"path": f"f{i}.txt", "content": "x"} for i in range(11)], "at most 10 files"),
     ([{"path": "big.txt", "content": "x" * 200_001}], "too large")],
)  # fmt: skip
def test_file_checks(changes, message):
    from app.agent.actions import check_files
    from app.agent.core import ToolError

    with pytest.raises(ToolError, match=message):
        check_files(changes)
