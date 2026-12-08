"""RDS + Bedrock readiness: external database settings, the embeddings connector, Bedrock
embeddings, per-model HNSW indexes and the admin memory API."""

import io
import json
import secrets
import ssl
from typing import Any
from urllib.parse import quote

import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from pgvector.sqlalchemy import Vector
from sqlalchemy import select, text
from sqlalchemy.dialects import postgresql

from app.connectors import store
from app.connectors.runtime import Runtime, assistant_settings, pick_embeddings
from app.db import connect_args, ssl_context
from app.llm.client import BedrockEmbedder, Embedder, EmbeddingsSpec, make_embedder
from app.models import KbEntry
from app.services.assistant import HNSW_MAX_DIM, ensure_vector_index, vector_index_name
from scripts import fake_llm
from tests.conftest import LLM_KEY, Actors, make_assistant, make_settings
from tests.test_assistant import approve, known_fix, resolve, run_draft

# a password with characters that must be escaped in a URL (made per run)
DB_PASSWORD = secrets.token_hex(4) + "@:/" + secrets.token_hex(4)
DB_PASSWORD_IN_URL = quote(DB_PASSWORD, safe="")

# --- external database settings ---------------------------------------------------------------


def test_database_url_from_parts_and_direct_host():
    s = make_settings(
        database_host="portal.proxy-abc.eu-west-1.rds.amazonaws.com",
        database_port=5432,
        database_name="portal",
        database_user="portal_app",
        database_password=DB_PASSWORD,
        database_direct_host="portal.cluster-abc.eu-west-1.rds.amazonaws.com",
    )
    pooled = s.sqlalchemy_url()
    # the reserved characters are escaped in the URL
    assert pooled.startswith(
        f"postgresql+asyncpg://portal_app:{DB_PASSWORD_IN_URL}@portal.proxy-abc"
    )
    assert pooled.endswith(":5432/portal")
    assert "@portal.cluster-abc" in s.sqlalchemy_url(direct=True)


def test_database_url_falls_back_to_the_full_url():
    s = make_settings(database_direct_host="db-direct")
    assert s.sqlalchemy_url() == s.database_url
    assert "@db-direct:5433/" in s.sqlalchemy_url(direct=True)


@pytest.mark.parametrize(
    ("mode", "check_hostname", "verify"),
    [
        ("require", False, ssl.CERT_NONE),
        ("verify-ca", False, ssl.CERT_REQUIRED),
        ("verify-full", True, ssl.CERT_REQUIRED),
    ],
)
def test_tls_modes(mode, check_hostname, verify):
    ctx = ssl_context(make_settings(database_sslmode=mode))
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.check_hostname is check_hostname and ctx.verify_mode == verify


def test_tls_off_and_statement_timeout():
    args = connect_args(make_settings(database_statement_timeout_ms=30000))
    assert args["ssl"] is False
    assert args["server_settings"] == {"statement_timeout": "30000"}


def test_ca_bundle_is_loaded(tmp_path):
    from datetime import UTC, datetime, timedelta

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-rds-ca")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    bundle = tmp_path / "ca.pem"
    bundle.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    ctx = ssl_context(
        make_settings(database_sslmode="verify-full", database_ssl_root_cert=str(bundle))
    )
    assert ctx.cert_store_stats()["x509_ca"] == 1


# --- embeddings connector ---------------------------------------------------------------------


def test_embeddings_config_is_validated():
    cfg = store.validate_config("embeddings", {"provider": "bedrock", "dimensions": 512})
    assert cfg.model == "amazon.titan-embed-text-v2:0" and cfg.dimensions == 512
    with pytest.raises(store.ConnectorError, match="provider"):
        store.validate_config("embeddings", {"provider": "azure"})
    with pytest.raises(store.ConnectorError, match="dimensions"):
        store.validate_config("embeddings", {"dimensions": -1})


def test_embeddings_connector_wins_over_the_llm_fallback():
    llm = make_settings()
    fallback = pick_embeddings(None, llm)
    assert fallback == EmbeddingsSpec(
        provider="litellm", model="fake-embed", base_url="http://fake-llm", api_key=LLM_KEY
    )
    cfg = store.validate_config(
        "embeddings", {"provider": "bedrock", "model": "amazon.titan-embed-text-v2:0"}
    )
    conn = store.Resolved("embeddings", "embeddings", "git", True, cfg,
                          {"aws_access_key_id": "AKIA", "aws_secret_access_key": "s"})  # fmt: skip
    spec = pick_embeddings(conn, llm)
    assert (spec.provider, spec.dimensions, spec.aws_access_key_id) == ("bedrock", 1024, "AKIA")
    # no embedding model anywhere: lookups use full-text search
    assert (
        pick_embeddings(None, assistant_settings(make_settings(llm_embedding_model=""), None))
        is None
    )


def test_bedrock_llm_connector_passes_aws_keys():
    cfg = store.validate_config(
        "llm", {"provider": "bedrock", "model": "anthropic.claude-opus-5-5"}
    )
    conn = store.Resolved("llm", "llm", "ui", True, cfg, {"aws_access_key_id": "AKIA"})
    s = assistant_settings(make_settings(), conn)
    assert s.llm_provider == "bedrock" and s.llm_configured
    assert s.aws_access_key_id.get_secret_value() == "AKIA"


class FakeBedrock:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def invoke_model(self, **kwargs: Any) -> dict[str, Any]:
        body = json.loads(kwargs["body"])
        self.calls.append({"modelId": kwargs["modelId"], **body})
        if "texts" in body:
            vectors = [[0.1, 0.2, 0.3] for _ in body["texts"]]
            return {"body": io.BytesIO(json.dumps({"embeddings": vectors}).encode())}
        dims = body.get("dimensions", 1024)
        return {"body": io.BytesIO(json.dumps({"embedding": [0.01] * dims}).encode())}


async def test_bedrock_titan_and_cohere_requests():
    fake = FakeBedrock()
    titan = BedrockEmbedder(
        EmbeddingsSpec(provider="bedrock", model="amazon.titan-embed-text-v2:0", dimensions=512),
        client=fake,
    )
    vectors = await titan.embed(["a", "b"])
    assert [len(v) for v in vectors] == [512, 512]
    assert fake.calls[0] == {"modelId": "amazon.titan-embed-text-v2:0", "inputText": "a",
                             "normalize": True, "dimensions": 512}  # fmt: skip
    cohere = BedrockEmbedder(
        EmbeddingsSpec(provider="bedrock", model="cohere.embed-english-v3"), client=fake
    )
    assert len(await cohere.embed(["x", "y", "z"])) == 3
    assert fake.calls[-1]["input_type"] == "search_document"


def test_make_embedder_picks_the_provider():
    assert make_embedder(None) is None
    assert isinstance(
        make_embedder(EmbeddingsSpec(provider="openai", model="m", base_url="http://x")), Embedder
    )
    assert isinstance(
        make_embedder(EmbeddingsSpec(provider="bedrock", model="amazon.titan-embed-text-v2:0")),
        BedrockEmbedder,
    )


# --- dimensions and the HNSW index ------------------------------------------------------------


async def test_dimension_change_reembeds_and_indexes(actors, db):
    t = await resolve(actors)
    await run_draft(db)
    await approve(actors, t["key"])  # embedded with the fallback: 256 dimensions
    async with db() as session:
        entry = await session.scalar(select(KbEntry))
        assert (entry.embedding_model, entry.embedding_dim) == ("fake-embed", 256)

        spec = EmbeddingsSpec(provider="litellm", model="fake-embed", base_url="http://fake-llm",
                              api_key="k", dimensions=512)  # fmt: skip
        assistant = make_assistant(make_settings(), spec)
        stale = await session.scalars(select(KbEntry).where(assistant.needs_embedding()))
        assert len(stale.all()) == 1
        await assistant.embed_entries(session, [entry])
        assert entry.embedding_dim == 512
        assert fake_llm.calls[-1]["body"]["dimensions"] == 512

        name = vector_index_name("fake-embed", 512)
        indexdef = await session.scalar(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = :n"), {"n": name}
        )
        assert "hnsw" in indexdef and "vector(512)" in indexdef and "vector_cosine_ops" in indexdef

        # the search casts the same way as the index expression (the planner then can use it;
        # checked with EXPLAIN on a committed index in docs/aws-setup.md, not possible here
        # because an index built in the test's own transaction isn't visible to it yet)
        cast = KbEntry.embedding.cast(Vector(512)).cosine_distance([0.0] * 512)
        compiled = str(cast.compile(dialect=postgresql.dialect()))
        assert "CAST(kb_entries.embedding AS VECTOR(512))" in compiled
        assert "(embedding)::vector(512)" in indexdef


async def test_index_is_skipped_for_very_large_vectors(db):
    async with db() as session:
        assert await ensure_vector_index(session, "big-model", HNSW_MAX_DIM + 1) is None


# --- memory -----------------------------------------------------------------------------------


async def test_admins_add_memory_that_the_assistant_uses(actors, db):
    body = {
        "source": "runbook",
        "title": "Rotate the Kafka client certificates",
        "content": "Kafka client certificates expire every 90 days and producers start failing.",
        "fix": "Run the cert-rotate Jenkins job for the cluster, then restart the producers.",
        "shareable": True,
    }
    assert (
        await actors.call("contributor", "POST", "/api/admin/memory", json=body)
    ).status_code == 403
    resp = await actors.call("admin", "POST", "/api/admin/memory", json=body)
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["counts"] == {"runbook": 1}
    [item] = data["items"]
    assert item["embedded"] is True and item["source"] == "runbook"

    found = await known_fix(actors, title="Kafka client certificates expire, producers failing")
    assert [i["title"] for i in found["items"]] == [body["title"]]
    assert found["items"][0]["ticket_key"] is None

    # not shareable: only the team gets it
    resp = await actors.call("admin", "PUT", f"/api/admin/memory/{item['id']}",
                             json={**body, "shareable": False})  # fmt: skip
    assert resp.status_code == 200
    assert (await known_fix(actors, title="Kafka client certificates expire"))["items"] == []
    team = await known_fix(actors, "contributor", title="Kafka client certificates expire")
    assert len(team["items"]) == 1

    resp = await actors.call("admin", "DELETE", f"/api/admin/memory/{item['id']}")
    assert resp.json()["items"] == []


async def test_ticket_summaries_are_not_editable_as_memory(actors, db):
    t = await resolve(actors)
    await run_draft(db)
    await approve(actors, t["key"])
    async with db() as session:
        entry = await session.scalar(select(KbEntry))
    resp = await actors.call("admin", "DELETE", f"/api/admin/memory/{entry.id}")
    assert resp.status_code == 404
    listed = (await actors.call("admin", "GET", "/api/admin/memory")).json()
    assert listed["counts"] == {"ticket_fix": 1} and listed["items"] == []


async def test_runtime_uses_an_embeddings_connector(app_factory, tmp_path):
    folder = tmp_path / "connectors"
    folder.mkdir()
    (folder / "embeddings.yaml").write_text(
        """
apiVersion: portal.devops/v1alpha1
kind: Connector
metadata: {name: embeddings}
spec:
  type: embeddings
  config: {provider: openai, base_url: http://fake-llm, model: fake-embed-2, dimensions: 512}
""",
        encoding="utf-8",
    )
    app = app_factory(
        connectors_path=str(folder), connectors_encryption_key=Fernet.generate_key().decode()
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        admin = await Actors(c).ready("admin")
        rows = {
            r["name"]: r for r in (await admin.call("admin", "GET", "/api/admin/connectors")).json()
        }
        assert rows["embeddings"]["in_use"] and rows["embeddings"]["source"] == "git"
        await admin.call("admin", "GET", "/api/assistant/status")  # builds the assistant
        runtime: Runtime = app.state.runtime
        assert runtime.assistant.embedder.model == "fake-embed-2"
        assert runtime.assistant.embedder.spec.dimensions == 512


async def test_concurrent_index_creators_do_not_fail(engine):
    """Two transactions creating the same new index at once: both succeed, one index exists."""
    import asyncio

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.services import assistant as assistant_svc

    model, dim = f"race-model-{asyncio.get_running_loop().time()}", 8
    name = vector_index_name(model, dim)
    assistant_svc._known_indexes.discard(name)
    started = asyncio.Event()

    async def create() -> None:
        async with AsyncSession(engine) as session:
            await ensure_vector_index(session, model, dim)
            started.set()
            await asyncio.sleep(0.3)  # hold the transaction open so the other one overlaps
            await session.commit()

    try:
        await asyncio.gather(create(), create())
        async with engine.connect() as conn:
            count = await conn.scalar(
                text("SELECT count(*) FROM pg_indexes WHERE indexname = :n"), {"n": name}
            )
        assert count == 1
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(f"DROP INDEX IF EXISTS {name}"))
        assistant_svc._known_indexes.discard(name)


async def test_wait_for_schema_sees_the_migrated_test_database(engine):
    from scripts import wait_for_schema
    from tests.conftest import TEST_DB_URL

    want = wait_for_schema.heads()
    assert want and await wait_for_schema.current(TEST_DB_URL, {}) == want
