import pytest
from pydantic import ValidationError

from tests.conftest import make_settings


async def test_liveness(client):
    resp = await client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_readiness_checks_database(client):
    resp = await client.get("/api/health/ready")
    assert resp.status_code == 200


def test_dev_auth_refused_in_production():
    with pytest.raises(ValidationError, match="not allowed"):
        make_settings(env="production", auth_mode="dev")


def test_short_dev_secret_refused():
    with pytest.raises(ValidationError, match="32 characters"):
        make_settings(dev_auth_secret="short")


def test_an_unset_dev_secret_becomes_a_random_one():
    a, b = make_settings(dev_auth_secret=""), make_settings(dev_auth_secret="")
    assert len(a.dev_auth_secret.get_secret_value()) >= 32
    assert a.dev_auth_secret.get_secret_value() != b.dev_auth_secret.get_secret_value()


def test_entra_mode_needs_tenant_and_client():
    with pytest.raises(ValidationError, match="ENTRA_TENANT_ID"):
        make_settings(auth_mode="entra")


def test_default_api_scope():
    settings = make_settings(auth_mode="entra", entra_tenant_id="t", entra_client_id="abc")
    assert settings.api_scope == "api://abc/access_as_user"
