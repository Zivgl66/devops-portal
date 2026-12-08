"""Connectors: schema validation, Git > UI > env precedence, secrets never echoed, admin API."""

import json
import secrets

import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.connectors import store
from app.connectors.types import CheckResult
from app.models import Connector
from scripts import fake_llm
from tests.conftest import LLM_KEY, Actors, make_settings

KEY = Fernet.generate_key().decode()
SECRET = secrets.token_hex(12)
URL = "/api/admin/connectors"


def llm(name: str = "llm", **config) -> dict:
    return {
        "name": name,
        "type": "llm",
        "config": {"provider": "litellm", "base_url": "http://gateway-ui", **config},
        "secrets": {"api_key": SECRET},
    }


@pytest.fixture
async def admin_app(app_factory, tmp_path):
    """An app with an encryption key; yields (actors, app, connectors dir)."""
    folder = tmp_path / "connectors"
    folder.mkdir()
    app = app_factory(
        connectors_encryption_key=KEY,
        connectors_path=str(folder),
        connectors_secrets_dir=str(tmp_path / "secrets"),
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield await Actors(c).ready("admin", "contributor", "user"), app, folder


def by_name(rows: list[dict]) -> dict[str, dict]:
    return {r["name"]: r for r in rows}


# --- types & validation ----------------------------------------------------------------------


async def test_types_describe_their_form(actors):
    types = (await actors.call("admin", "GET", f"{URL}/types")).json()
    llm_type = next(t for t in types if t["type"] == "llm")
    assert llm_type["secret_fields"] == [
        "api_key", "aws_access_key_id", "aws_secret_access_key", "aws_session_token",
    ] and llm_type["writes"] is False  # fmt: skip
    props = llm_type["schema"]["properties"]
    assert props["provider"]["enum"] == ["litellm", "anthropic", "bedrock"]
    assert "api_key" not in props  # secrets aren't part of the config


async def test_admin_only(actors):
    for persona in ("contributor", "user"):
        assert (await actors.call(persona, "GET", URL)).status_code == 403


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({**llm(), "type": "nope"}, "unknown connector type"),
        (llm(provider="openai"), "provider"),
        (llm(colour="blue"), "colour"),
        ({**llm(), "secrets": {"password": "x"}}, "unknown secret field"),
        ({**llm(), "name": "Bad Name"}, None),
    ],
)
async def test_config_is_validated(admin_app, body, message):
    actors, _, _ = admin_app
    resp = await actors.call("admin", "POST", URL, json=body)
    assert resp.status_code == 422
    if message:
        assert message in resp.text


# --- the implicit env connector ---------------------------------------------------------------


async def test_env_settings_show_as_a_deprecated_connector(actors):
    rows = by_name((await actors.call("admin", "GET", URL)).json())
    env = rows["llm"]
    assert env["source"] == "env" and env["in_use"] is True
    assert env["config"]["base_url"] == "http://fake-llm"
    assert env["secrets"]["api_key"] is True
    assert LLM_KEY not in json.dumps(rows)


# --- UI connectors ---------------------------------------------------------------------------


async def test_ui_connector_secrets_are_encrypted_and_never_returned(admin_app, db):
    actors, app, _ = admin_app
    resp = await actors.call("admin", "POST", URL, json=llm(chat_model="claude-sonnet-5-5"))
    assert resp.status_code == 201, resp.text
    assert SECRET not in resp.text
    row = by_name(resp.json())["llm"]
    assert row["source"] == "ui" and row["in_use"] and row["secrets"]["api_key"] is True
    assert SECRET not in (await actors.call("admin", "GET", URL)).text
    async with db() as session:
        stored = await session.scalar(select(Connector).where(Connector.name == "llm"))
        assert SECRET not in stored.secrets_encrypted
        assert store.decrypt_secrets(make_settings(connectors_encryption_key=KEY),
                                     stored.secrets_encrypted) == {"api_key": SECRET}  # fmt: skip

    # the assistant now runs on it: the chat goes to its chat model
    await actors.call("user", "POST", "/api/assistant/chat", json={"message": "deploys hang"})
    assert fake_llm.calls[-1]["body"]["model"] == "claude-sonnet-5-5"
    assert app.state.runtime.connector.source == "ui"


async def test_update_keeps_or_clears_secrets(admin_app):
    actors, app, _ = admin_app
    await actors.call("admin", "POST", URL, json=llm("gw"))
    body = {**llm("gw", model="claude-sonnet-5-5"), "secrets": {}}
    rows = by_name((await actors.call("admin", "PUT", f"{URL}/gw", json=body)).json())
    assert rows["gw"]["config"]["model"] == "claude-sonnet-5-5"
    assert rows["gw"]["secrets"]["api_key"] is True  # left out: kept
    body["secrets"] = {"api_key": ""}
    rows = by_name((await actors.call("admin", "PUT", f"{URL}/gw", json=body)).json())
    assert rows["gw"]["secrets"]["api_key"] is False  # "": cleared
    resp = await actors.call("admin", "PUT", f"{URL}/gw", json={**body, "name": "other"})
    assert resp.status_code == 422
    rows = by_name((await actors.call("admin", "DELETE", f"{URL}/gw")).json())
    assert "gw" not in rows


async def test_secrets_need_an_encryption_key(actors):
    resp = await actors.call("admin", "POST", URL, json=llm("gw"))
    assert resp.status_code == 422 and "PORTAL_CONNECTORS_ENCRYPTION_KEY" in resp.text
    # without secrets it's fine
    resp = await actors.call("admin", "POST", URL, json={**llm("gw"), "secrets": {}})
    assert resp.status_code == 201


async def test_disabled_connectors_are_not_used(admin_app):
    actors, app, _ = admin_app
    await actors.call("admin", "POST", URL, json={**llm(), "enabled": False})
    rows = by_name((await actors.call("admin", "GET", URL)).json())
    assert rows["llm"]["in_use"] is False
    status = (await actors.call("user", "GET", "/api/assistant/status")).json()
    assert status["chat"] is False  # an llm connector exists, so env settings no longer apply


# --- Git connectors --------------------------------------------------------------------------

GIT_DOC = """
apiVersion: portal.devops/v1alpha1
kind: Connector
metadata: {name: llm}
spec:
  type: llm
  config:
    provider: litellm
    base_url: ${GATEWAY_URL:-http://gateway-from-git}
    model: claude-opus-5-5
    embedding_model: fake-embed
  secretRef: {name: llm-gateway, keys: {api_key: token}}
---
apiVersion: portal.devops/v1alpha1
kind: Connector
metadata: {name: broken}
spec:
  type: llm
  config: {provider: openai}
"""


async def test_git_connectors_win_and_are_read_only(admin_app, tmp_path, monkeypatch):
    actors, app, folder = admin_app
    (folder / "connectors.yaml").write_text(GIT_DOC, encoding="utf-8")
    secret_dir = tmp_path / "secrets" / "llm-gateway"
    secret_dir.mkdir(parents=True)
    (secret_dir / "token").write_text(SECRET + "\n", encoding="utf-8")
    monkeypatch.delenv("GATEWAY_URL", raising=False)
    app.state.runtime.invalidate()

    rows = by_name((await actors.call("admin", "GET", URL)).json())
    git = rows["llm"]
    assert git["source"] == "git" and git["in_use"]
    assert git["config"]["base_url"] == "http://gateway-from-git"  # ${VAR:-default}
    assert git["secrets"]["api_key"] is True and SECRET not in json.dumps(rows)
    assert rows["broken"]["error"] and "provider" in rows["broken"]["error"]
    assert rows["broken"]["in_use"] is False

    # the UI can't create, change or delete a Git connector
    assert (await actors.call("admin", "POST", URL, json=llm())).status_code == 409
    assert (await actors.call("admin", "PUT", f"{URL}/llm", json=llm())).status_code == 409
    assert (await actors.call("admin", "DELETE", f"{URL}/llm")).status_code == 409


async def test_git_hides_a_ui_connector_with_the_same_name(admin_app):
    actors, app, folder = admin_app
    await actors.call("admin", "POST", URL, json=llm())
    (folder / "llm.yaml").write_text(GIT_DOC.split("---")[0], encoding="utf-8")
    rows = (await actors.call("admin", "GET", URL)).json()
    assert [(r["name"], r["source"]) for r in rows] == [("llm", "git")]


def test_secret_ref_reads_env_vars(monkeypatch, tmp_path):
    monkeypatch.setenv("PORTAL_SECRET_LLM_GATEWAY_TOKEN", "from-env")
    settings = make_settings(connectors_secrets_dir=str(tmp_path))
    ref = store.SecretRef(name="llm-gateway", keys={"api_key": "token"})
    assert store.read_secret_ref(settings, ref) == {"api_key": "from-env"}


def test_an_env_var_wins_over_a_mounted_secret(monkeypatch, tmp_path):
    (tmp_path / "llm-gateway").mkdir()
    (tmp_path / "llm-gateway" / "token").write_text("from-file\n", encoding="utf-8")
    settings = make_settings(connectors_secrets_dir=str(tmp_path))
    ref = store.SecretRef(name="llm-gateway", keys={"api_key": "token"})
    assert store.read_secret_ref(settings, ref) == {"api_key": "from-file"}
    monkeypatch.setenv("PORTAL_SECRET_LLM_GATEWAY_TOKEN", "from-env")
    assert store.read_secret_ref(settings, ref) == {"api_key": "from-env"}
    monkeypatch.setenv("PORTAL_SECRET_LLM_GATEWAY_TOKEN", "")  # empty = not set
    assert store.read_secret_ref(settings, ref) == {"api_key": "from-file"}


def test_pick_prefers_the_connector_named_after_its_type():
    cfg = store.validate_config("llm", {"base_url": "http://x"})
    a = store.Resolved("aaa", "llm", "ui", True, cfg)
    b = store.Resolved("llm", "llm", "git", True, cfg)
    off = store.Resolved("llm", "llm", "git", False, cfg)
    assert store.pick([a, b], "llm") is b
    assert store.pick([a, off], "llm") is a
    assert store.pick([off], "llm") is None


# --- test connection -------------------------------------------------------------------------


async def test_test_connection_records_the_result(admin_app):
    actors, app, _ = admin_app
    await actors.call("admin", "POST", URL, json=llm("gw"))
    seen = {}

    async def fake_test(settings, config, secrets):
        seen.update(secrets)
        return CheckResult(True, f"messages ok via {config.base_url}")

    app.state.connector_tests["llm"] = fake_test
    resp = await actors.call("admin", "POST", f"{URL}/gw/test")
    assert resp.json()["ok"] is True and "gateway-ui" in resp.json()["message"]
    assert seen == {"api_key": SECRET}  # the decrypted secret reached the check, not the client
    assert SECRET not in resp.text
    row = by_name((await actors.call("admin", "GET", URL)).json())["gw"]
    assert row["last_test"]["ok"] is True
    assert (await actors.call("admin", "POST", f"{URL}/nope/test")).status_code == 404
