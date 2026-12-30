"""The diagnosis agent: tool loop against the fake LLM and a fake Kubernetes API, the run API,
the kill switch, auto-run, redaction and the namespace guard."""

import asyncio
import base64
import os
import secrets
import string
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select, update

from app.agent import runner
from app.agent.infra import InfraError, ServiceInfra, validate_infra
from app.agent.kubernetes import KubernetesClient
from app.agent.redact import MAX_CHARS, clean, redact
from app.agent.service import AgentPool
from app.agent.tools import Cluster, ToolContext, ToolError
from app.models import AgentRun, AgentStep
from scripts import fake_k8s
from tests.conftest import Actors
from tests.test_tickets import PROBLEM

TOKEN = secrets.token_hex(12)


def kube() -> httpx.ASGITransport:
    return httpx.ASGITransport(app=fake_k8s.app)


async def add_cluster(actors: Actors, token: str = TOKEN) -> None:
    resp = await actors.call("admin", "POST", "/api/admin/connectors", json={
        "name": "kubernetes", "type": "kubernetes",
        "config": {"api_url": "http://fake-k8s", "namespaces": []},
        "secrets": {"token": token},
    })  # fmt: skip
    assert resp.status_code == 201, resp.text


async def add_service(actors: Actors, infra: dict | None = None) -> str:
    infra = (
        infra
        if infra is not None
        else {"kubernetes": {"namespace": "shop", "label_selector": "app=checkout-api",
                             "deployment": "checkout-api"}}
    )  # fmt: skip
    resp = await actors.call("admin", "POST", "/api/admin/services",
                             json={"name": "checkout-api", "infra": infra})  # fmt: skip
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def ticket_for(actors: Actors, service_id: str | None) -> str:
    resp = await actors.call("user", "POST", "/api/tickets", json={
        **PROBLEM, "title": "Checkout is down", "service_id": service_id,
    })  # fmt: skip
    assert resp.status_code == 201, resp.text
    return resp.json()["key"]


async def start(actors: Actors, key: str) -> dict:
    resp = await actors.call("contributor", "POST", f"/api/tickets/{key}/agent/runs")
    assert resp.status_code == 201, resp.text
    return resp.json()["runs"][0]


async def run_queued(app, db, transport=None) -> str:
    async with db() as s:
        run_id = await runner.claim_next(s)
    assert run_id is not None
    async with db() as s:
        assistant = await app.state.runtime.get_assistant(s)
    return await runner.run_agent(
        db, app.state.settings, assistant, run_id, kube_transport=transport or kube()
    )


async def state(actors: Actors, key: str) -> dict:
    resp = await actors.call("contributor", "GET", f"/api/tickets/{key}/agent")
    assert resp.status_code == 200, resp.text
    return resp.json()


# --- the loop -----------------------------------------------------------------------------------


async def test_agent_diagnoses_a_crash_loop(env, db):
    actors, app = env
    await add_cluster(actors)
    key = await ticket_for(actors, await add_service(actors))
    queued = await start(actors, key)
    assert queued["status"] == "queued" and queued["trigger"] == "manual"

    assert await run_queued(app, db) == "succeeded"

    run = (await state(actors, key))["runs"][0]
    assert run["status"] == "succeeded" and run["tool_calls"] == 3
    tools = [s["tool"] for s in run["steps"] if s["kind"] == "tool_call"]
    assert tools == ["k8s_list_pods", "k8s_pod_events", "k8s_pod_logs"]
    first = next(s for s in run["steps"] if s["kind"] == "tool_call")
    assert first["input"] == {"namespace": "shop", "label_selector": "app=checkout-api"}
    assert "CrashLoopBackOff" in first["output"] and not first["is_error"]
    assert run["steps"][-1]["kind"] == "final"
    for section in ("## Summary", "## Evidence", "## Likely root cause", "## Proposed fix"):
        assert section in run["result"]
    assert "PAYMENTS_API_URL" in run["result"] and "CrashLoopBackOff" in run["result"]
    assert "Back-off restarting" in run["result"]  # the Warning event, not a routine one
    # the password in the log's connection string never reached the model or the run log
    assert all(fake_k8s.LEAKED_PASSWORD not in (s["output"] or "") for s in run["steps"])
    assert "[REDACTED]@db" in run["steps"][-2]["output"]

    # the result is an internal note: the team sees it, the requester doesn't
    team = (await actors.call("contributor", "GET", f"/api/tickets/{key}")).json()
    notes = [a for a in team["activity"] if a["kind"] == "comment"]
    assert notes and notes[-1]["internal"] and "Diagnosis agent" in notes[-1]["body"]
    mine = (await actors.call("user", "GET", f"/api/tickets/{key}")).json()
    assert not any("Diagnosis agent" in (a.get("body") or "") for a in mine["activity"])
    bell = (await actors.call("contributor", "GET", "/api/notifications")).json()
    assert any(n["kind"] == "agent_done" for n in bell["items"])


async def test_without_a_cluster_the_agent_says_so(env, db):
    actors, app = env
    key = await ticket_for(actors, None)
    await start(actors, key)
    assert await run_queued(app, db) == "succeeded"
    run = (await state(actors, key))["runs"][0]
    assert run["tool_calls"] == 0 and "no cluster" in run["result"]


async def test_tool_errors_go_back_to_the_model(env, db):
    actors, app = env
    await add_cluster(actors, token="forbidden")
    key = await ticket_for(actors, await add_service(actors))
    await start(actors, key)
    assert await run_queued(app, db) == "succeeded"
    step = next(
        s for s in (await state(actors, key))["runs"][0]["steps"] if s["kind"] == "tool_call"
    )
    assert step["is_error"] and "not allowed (403)" in step["output"]


async def test_budget_ends_the_loop(env, db):
    actors, app = env
    await add_cluster(actors)
    key = await ticket_for(actors, await add_service(actors))
    await start(actors, key)
    async with db() as s:
        run_id = await runner.claim_next(s)
        assistant = await app.state.runtime.get_assistant(s)
    outcome = await runner.run_agent(db, app.state.settings, assistant, run_id,
                                     limits=runner.Limits(max_tool_calls=1),
                                     kube_transport=kube())  # fmt: skip
    assert outcome == "succeeded"
    run = (await state(actors, key))["runs"][0]
    assert run["tool_calls"] == 1 and run["result"]


async def test_cancel_stops_a_running_run(env, db):
    actors, app = env
    await add_cluster(actors)
    key = await ticket_for(actors, await add_service(actors))
    run = await start(actors, key)
    async with db() as s:
        run_id = await runner.claim_next(s)
    resp = await actors.call("contributor", "POST", f"/api/agent/runs/{run['id']}/cancel")
    assert resp.json()["runs"][0]["status"] == "cancelling"
    async with db() as s:
        assistant = await app.state.runtime.get_assistant(s)
    assert await runner.run_agent(db, app.state.settings, assistant, run_id,
                                  kube_transport=kube()) == "cancelled"  # fmt: skip
    after = (await state(actors, key))["runs"][0]
    assert after["status"] == "cancelled" and after["result"] is None
    # a finished run can't be cancelled again, and a new one can start
    resp = await actors.call("contributor", "POST", f"/api/agent/runs/{run['id']}/cancel")
    assert resp.status_code == 409
    await start(actors, key)


async def test_cancel_a_queued_run(env):
    actors, _ = env
    key = await ticket_for(actors, None)
    run = await start(actors, key)
    resp = await actors.call("contributor", "POST", f"/api/agent/runs/{run['id']}/cancel")
    assert resp.json()["runs"][0]["status"] == "cancelled"


# --- API rules -----------------------------------------------------------------------------------


async def test_team_only(env):
    actors, _ = env
    key = await ticket_for(actors, None)
    assert (await actors.call("user", "GET", f"/api/tickets/{key}/agent")).status_code == 403
    resp = await actors.call("user", "POST", f"/api/tickets/{key}/agent/runs")
    assert resp.status_code == 403
    assert (await actors.call("contributor", "GET", "/api/admin/agent")).status_code == 403


async def test_one_run_at_a_time(env):
    actors, _ = env
    key = await ticket_for(actors, None)
    await start(actors, key)
    resp = await actors.call("contributor", "POST", f"/api/tickets/{key}/agent/runs")
    assert resp.status_code == 409


async def test_kill_switch(env, db):
    actors, _ = env
    key = await ticket_for(actors, None)
    await start(actors, key)
    resp = await actors.call("admin", "PUT", "/api/admin/agent", json={"enabled": False})
    assert resp.status_code == 200 and resp.json()["enabled"] is False
    assert resp.json()["runs"][0]["status"] == "cancelled"  # queued work is dropped
    resp = await actors.call("contributor", "POST", f"/api/tickets/{key}/agent/runs")
    assert resp.status_code == 503 and "switched off" in resp.json()["detail"]
    async with db() as s:
        assert await runner.claim_next(s) is None
    await actors.call("admin", "PUT", "/api/admin/agent", json={"enabled": True})
    await start(actors, key)


async def test_kill_switch_stops_a_running_run(env, db):
    actors, app = env
    key = await ticket_for(actors, None)
    await start(actors, key)
    async with db() as s:
        run_id = await runner.claim_next(s)
    await actors.call("admin", "PUT", "/api/admin/agent", json={"enabled": False})
    async with db() as s:
        assistant = await app.state.runtime.get_assistant(s)
    assert await runner.run_agent(db, app.state.settings, assistant, run_id) == "cancelled"
    async with db() as s:
        run = await s.get(AgentRun, run_id)
        assert run.error == "stopped by the kill switch"


async def test_rate_and_share(env, db):
    actors, app = env
    key = await ticket_for(actors, None)
    run = await start(actors, key)
    resp = await actors.call("contributor", "POST", f"/api/agent/runs/{run['id']}/rating",
                             json={"rating": "up"})  # fmt: skip
    assert resp.status_code == 409  # not finished yet
    await run_queued(app, db)
    resp = await actors.call("contributor", "POST", f"/api/agent/runs/{run['id']}/rating",
                             json={"rating": "down"})  # fmt: skip
    assert resp.json()["runs"][0]["rating"] == "down"
    url = f"/api/agent/runs/{run['id']}/share"
    resp = await actors.call("contributor", "POST", url, json={"body": "We're on it: config."})
    assert resp.status_code == 200 and resp.json()["runs"][0]["shared"] is True
    assert (
        await actors.call("contributor", "POST", url, json={"body": "again"})
    ).status_code == 409
    mine = (await actors.call("user", "GET", f"/api/tickets/{key}")).json()
    assert any(a.get("body") == "We're on it: config." for a in mine["activity"])


# --- auto-run, service mapping ------------------------------------------------------------------


async def test_auto_run_for_mapped_services(env):
    actors, _ = env
    types = (await actors.call("admin", "GET", "/api/admin/ticket-types")).json()
    problem = next(t for t in types if t["key"] == "problem")
    resp = await actors.call("admin", "PATCH", f"/api/admin/ticket-types/{problem['id']}",
                             json={"agent_auto_run": True})  # fmt: skip
    assert resp.json()["agent_auto_run"] is True
    mapped = await ticket_for(actors, await add_service(actors))
    runs = (await state(actors, mapped))["runs"]
    assert len(runs) == 1 and runs[0]["trigger"] == "auto" and runs[0]["requested_by"] is None
    unmapped = await ticket_for(actors, None)  # nothing to look at: no run
    assert (await state(actors, unmapped))["runs"] == []


@pytest.mark.parametrize(
    "infra",
    [
        {"kubernetes": {"namespace": "Not_A_Namespace"}},
        {"kubernetes": {"namespace": "shop", "typo": 1}},
        {"argo": {}},
    ],
)
async def test_service_infra_is_validated(env, infra):
    actors, _ = env
    resp = await actors.call("admin", "POST", "/api/admin/services",
                             json={"name": "x", "infra": infra})  # fmt: skip
    assert resp.status_code == 422
    with pytest.raises(InfraError):
        validate_infra(infra)


async def test_service_infra_round_trips(env):
    actors, _ = env
    sid = await add_service(actors)
    rows = (await actors.call("admin", "GET", "/api/admin/services")).json()
    row = next(r for r in rows if r["id"] == sid)
    assert row["infra"]["kubernetes"]["namespace"] == "shop"
    resp = await actors.call("admin", "PATCH", f"/api/admin/services/{sid}",
                             json={"infra": {}})  # fmt: skip
    assert not any(resp.json()["infra"].values())


# --- worker -------------------------------------------------------------------------------------


async def test_pool_runs_queued_work(env, db):
    actors, app = env
    key = await ticket_for(actors, None)
    await start(actors, key)
    # one at a time: the test's sessions share one connection, so no concurrent work on it
    settings = app.state.settings.model_copy(update={"agent_concurrency": 1})
    pool = AgentPool(db, settings, app.state.runtime)
    assert await pool.fill() == 1
    await asyncio.gather(*pool.tasks)
    assert (await state(actors, key))["runs"][0]["status"] == "succeeded"


async def test_stale_runs_are_failed(env, db):
    actors, _ = env
    key = await ticket_for(actors, None)
    run = await start(actors, key)
    async with db() as s:
        await runner.claim_next(s)
        # the database's clock, like the code under test: this machine's may be hours off
        await s.execute(update(AgentRun).values(started_at=func.now() - timedelta(hours=1)))
        await s.commit()
    async with db() as s:
        assert await runner.reap_stale(s, 900) == 1
        row = await s.get(AgentRun, run["id"])
        assert row.status == "failed"
        steps = (await s.scalars(select(AgentStep).where(AgentStep.run_id == row.id))).all()
        assert steps == []


# --- pieces -------------------------------------------------------------------------------------


def test_redaction():
    # every secret is made at run time, so nothing secret-shaped sits in the source
    def b64(n: int) -> str:
        return base64.urlsafe_b64encode(os.urandom(n)).decode().rstrip("=")

    bearer, db_password = secrets.token_hex(10), secrets.token_hex(6)
    aws_secret = base64.b64encode(os.urandom(15)).decode()
    aws_key = "AKIA" + "".join(secrets.choice(string.ascii_uppercase) for _ in range(16))
    jwt = ".".join(["eyJ" + b64(15), "eyJ" + b64(15), b64(15)])
    key_body = b64(24)
    pem = "-----BEGIN RSA " + "PRIVATE KEY-----"
    text = (
        f"Authorization: Bearer {bearer}\n"
        f"postgres://app:{db_password}@db:5432/x\n"
        f"AWS_SECRET_ACCESS_KEY={aws_secret}\n"
        f"key {aws_key}\n"
        f"jwt {jwt}\n"
        f"{pem}\n{key_body}\n{pem.replace('BEGIN', 'END')}\n"
        "ok line"
    )
    out = redact(text)
    for secret in (bearer, db_password, aws_secret, aws_key, jwt.split(".")[2], key_body):
        assert secret not in out
    assert "ok line" in out and "postgres://[REDACTED]@db" in out


def test_truncation_keeps_head_and_tail():
    text = "start " + "x" * 20_000 + " end"
    out = clean(text)
    assert len(out) < MAX_CHARS + 100 and out.startswith("start") and out.endswith("end")
    assert "characters cut" in out


async def test_namespace_guard():
    client = KubernetesClient("http://fake-k8s", TOKEN, transport=kube())
    ctx = ToolContext(None, None, None, ServiceInfra(), "OPS",  # type: ignore[arg-type]
                      clusters={"kubernetes": Cluster("kubernetes", client, {"shop"})})  # fmt: skip
    cluster = ctx.cluster(None)
    assert ctx.namespace(cluster, "shop") == "shop"
    with pytest.raises(ToolError, match="not readable"):
        ctx.namespace(cluster, "kube-system")
    with pytest.raises(ToolError, match="unknown cluster"):
        ctx.cluster("prod")
    pods = await client.list_pods("shop", "app=checkout-api")
    assert pods[0]["containers"][0]["reason"] == "CrashLoopBackOff"
    assert pods[0]["containers"][0]["restarts"] == 14
    await client.aclose()


async def test_logs_fall_back_when_the_previous_run_is_gone(env, db, monkeypatch):
    """On a real cluster the crashed container can already be removed: read the current run."""
    actors, app = env
    pod = "checkout-api-7d9f8b6c5-x2k4p"
    logs = dict(fake_k8s.LOGS)
    logs[(pod, True)] = f"unable to retrieve container logs for containerd://{'a' * 12}"
    logs[(pod, False)] = "2026-12-07T10:00:30Z ERROR config: PAYMENTS_API_URL is not set\n"
    monkeypatch.setattr(fake_k8s, "LOGS", logs)
    await add_cluster(actors)
    key = await ticket_for(actors, await add_service(actors))
    await start(actors, key)
    assert await run_queued(app, db) == "succeeded"
    run = (await state(actors, key))["runs"][0]
    step = next(s for s in run["steps"] if s["tool"] == "k8s_pod_logs" and s["kind"] == "tool_call")
    assert step["output"].startswith("(the previous run's log is gone")
    assert "PAYMENTS_API_URL" in step["output"] and not step["is_error"]
