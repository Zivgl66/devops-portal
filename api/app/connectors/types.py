"""Connector types: what kinds of integration exist, what their config looks like, how to test them.

A type declares a pydantic model for its non-secret config, the names of its secret fields,
whether it can change anything outside the portal (`writes`), and an async `test()` health check.
The admin UI renders its form from `config_model.model_json_schema()`.

Only `llm` is implemented. Jira and email still read their PORTAL_* settings and move here next;
the Phase 5 read-only adapters (kubernetes, argocd, jenkins, prometheus, loki, elasticsearch,
cloudwatch, aws, nexus_iq) will be registered the same way.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings


@dataclass
class CheckResult:
    ok: bool
    message: str


class LlmConfig(BaseModel):
    """How the portal reaches Claude and the embedding model."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["litellm", "anthropic", "bedrock"] = Field(
        "litellm", description="litellm = your LiteLLM proxy; anthropic / bedrock = direct"
    )
    base_url: str = Field("", description="The proxy's URL (litellm only)")
    model: str = Field("claude-opus-5-5", description="Model or proxy alias for summaries")
    chat_model: str = Field("", description="Alias for the chat widget; empty = the model above")
    fallback_model: str = Field(
        "claude-opus-4-8", description="Tried once when the model declines; empty = none"
    )
    effort: Literal["", "low", "medium", "high", "xhigh", "max"] = Field(
        "low", description="output_config.effort; empty = the model's default"
    )
    embedding_model: str = Field(
        "",
        description="Embeddings alias on the proxy (fallback when there is no embeddings "
        "connector); empty = full-text search",
    )
    aws_region: str = Field("us-east-1", description="Region (bedrock only)")


class EmbeddingsConfig(BaseModel):
    """The model that turns knowledge (past fixes, runbooks, notes) into vectors for pgvector."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["litellm", "bedrock", "openai"] = Field(
        "litellm",
        description="litellm = your proxy's /embeddings; bedrock = Bedrock InvokeModel directly; "
        "openai = any OpenAI-compatible /embeddings",
    )
    base_url: str = Field("", description="The proxy's or server's URL (litellm / openai)")
    model: str = Field(
        "amazon.titan-embed-text-v2:0",
        description="Model id or proxy alias, e.g. amazon.titan-embed-text-v2:0",
    )
    dimensions: int = Field(
        1024, ge=0, le=4096, description="Vector size (Titan V2: 256, 512 or 1024); 0 = default"
    )
    batch_size: int = Field(64, ge=1, le=512, description="Texts per request")
    aws_region: str = Field("us-east-1", description="Region (bedrock only)")


AWS_SECRETS = ("aws_access_key_id", "aws_secret_access_key", "aws_session_token")


class KubernetesConfig(BaseModel):
    """One cluster, read-only. One connector per cluster; the name is what services refer to."""

    model_config = ConfigDict(extra="forbid")

    api_url: str = Field("", description="API server URL, e.g. https://k8s-prod.example:6443")
    in_cluster: bool = Field(
        False, description="Use the portal pod's own ServiceAccount (the cluster it runs in)"
    )
    verify_tls: bool = Field(True, description="Verify the API server's certificate")
    ca_cert: str = Field("", description="PEM of the cluster CA, if it isn't publicly trusted")
    namespaces: list[str] = Field(
        default_factory=list,
        description="Namespaces the agent may read, besides those mapped on services",
    )
    log_tail_lines: int = Field(200, ge=10, le=2000, description="Lines per log read")


@dataclass(frozen=True)
class ConnectorType:
    name: str
    label: str
    description: str
    config_model: type[BaseModel]
    secret_fields: tuple[str, ...]
    writes: bool
    test: Callable[[Settings, BaseModel, dict[str, str]], Awaitable[CheckResult]]
    # agent = only the agent container holds its secrets and runs its tools and tests
    runs_in: Literal["api", "agent"] = "api"

    def describe(self) -> dict[str, Any]:
        return {
            "type": self.name,
            "label": self.label,
            "description": self.description,
            "schema": self.config_model.model_json_schema(),
            "secret_fields": list(self.secret_fields),
            "writes": self.writes,
            "runs_in": self.runs_in,
        }


def llm_settings(base: Settings, config: LlmConfig, secrets: dict[str, str]) -> Settings:
    """The portal's settings with the LLM part taken from a connector."""
    return base.model_copy(
        update={
            "llm_provider": config.provider,
            "llm_base_url": config.base_url,
            "llm_api_key": type(base.llm_api_key)(secrets.get("api_key", "")),
            "llm_model": config.model,
            "llm_chat_model": config.chat_model,
            "llm_fallback_model": config.fallback_model,
            "llm_effort": config.effort,
            "llm_embedding_model": config.embedding_model,
            "aws_region": config.aws_region,
            **{k: type(base.llm_api_key)(secrets.get(k, "")) for k in AWS_SECRETS},
        }
    )


def embeddings_spec(config: EmbeddingsConfig, secrets: dict[str, str]):
    from app.llm.client import EmbeddingsSpec

    return EmbeddingsSpec(
        provider=config.provider,
        model=config.model,
        base_url=config.base_url,
        api_key=secrets.get("api_key", ""),
        dimensions=config.dimensions,
        batch_size=config.batch_size,
        aws_region=config.aws_region,
        **{k: secrets.get(k, "") for k in AWS_SECRETS},
    )


async def _test_llm(base: Settings, config: BaseModel, secrets: dict[str, str]) -> CheckResult:
    from anthropic import APIError

    from app.llm.client import EmbeddingError, EmbeddingsSpec, make_embedder, make_llm_client

    assert isinstance(config, LlmConfig)
    settings = llm_settings(base, config, secrets)
    if not settings.llm_configured:
        return CheckResult(False, "base_url is required for the litellm provider")
    client = make_llm_client(settings)
    try:
        msg = await client.with_options(max_retries=0, timeout=60).messages.create(
            model=config.model,
            max_tokens=2000,
            messages=[{"role": "user", "content": "Reply with exactly the word: ok"}],
        )
    except APIError as exc:
        return CheckResult(False, f"messages: {type(exc).__name__}: {exc}"[:500])
    except Exception as exc:  # noqa: BLE001 - connection errors, bad URLs, ...
        return CheckResult(False, f"messages: {type(exc).__name__}: {exc}"[:500])
    parts = [f"messages ok ({msg.model}, stop={msg.stop_reason})"]
    embedder = make_embedder(EmbeddingsSpec.from_settings(settings))
    if embedder is not None:
        try:
            [vector] = await embedder.embed(["pod is crash looping after deploy"])
            parts.append(f"embeddings ok ({len(vector)} dimensions)")
        except EmbeddingError as exc:
            return CheckResult(False, f"{parts[0]}; embeddings failed: {exc}"[:500])
        finally:
            await embedder.aclose()
    return CheckResult(True, "; ".join(parts))


async def _test_embeddings(
    base: Settings, config: BaseModel, secrets: dict[str, str]
) -> CheckResult:
    from app.llm.client import EmbeddingError, make_embedder

    assert isinstance(config, EmbeddingsConfig)
    if config.provider != "bedrock" and not config.base_url:
        return CheckResult(False, "base_url is required for the litellm and openai providers")
    embedder = make_embedder(embeddings_spec(config, secrets))
    assert embedder is not None
    try:
        [vector] = await embedder.embed(["pod is crash looping after deploy"])
    except EmbeddingError as exc:
        return CheckResult(False, f"embeddings failed: {exc}"[:500])
    finally:
        await embedder.aclose()
    if config.dimensions and len(vector) != config.dimensions:
        return CheckResult(
            False, f"got {len(vector)} dimensions, the connector says {config.dimensions}"
        )
    return CheckResult(True, f"embeddings ok ({config.model}, {len(vector)} dimensions)")


def kube_client(config: "KubernetesConfig", secrets: dict[str, str], transport: Any = None):
    import ssl

    from app.agent.kubernetes import KubernetesClient

    if config.in_cluster:
        return KubernetesClient.in_cluster(
            log_tail_lines=config.log_tail_lines, transport=transport
        )
    verify: Any = config.verify_tls
    if config.verify_tls and config.ca_cert.strip():
        verify = ssl.create_default_context(cadata=config.ca_cert)
    return KubernetesClient(
        config.api_url,
        secrets.get("token", ""),
        verify=verify,
        log_tail_lines=config.log_tail_lines,
        transport=transport,
    )


async def _test_kubernetes(
    base: Settings, config: BaseModel, secrets: dict[str, str]
) -> CheckResult:
    from app.agent.kubernetes import KubernetesError

    assert isinstance(config, KubernetesConfig)
    if not config.in_cluster and not config.api_url:
        return CheckResult(False, "set api_url, or in_cluster for the cluster the portal runs in")
    try:
        client = kube_client(config, secrets)
    except OSError as exc:
        return CheckResult(False, f"no in-cluster ServiceAccount here: {exc}")
    try:
        version = await client.version()
        parts = [f"API server {version}"]
        if config.namespaces:
            pods = await client.list_pods(config.namespaces[0])
            parts.append(f"{len(pods)} pods readable in {config.namespaces[0]}")
        return CheckResult(True, "; ".join(parts))
    except KubernetesError as exc:
        return CheckResult(False, str(exc))
    finally:
        await client.aclose()


REGISTRY: dict[str, ConnectorType] = {
    "llm": ConnectorType(
        name="llm",
        label="LLM gateway",
        description="Claude through your LiteLLM proxy (or Anthropic / Bedrock directly), plus "
        "the embedding model. Used by the assistant.",
        config_model=LlmConfig,
        secret_fields=("api_key", *AWS_SECRETS),
        writes=False,
        test=_test_llm,
    ),
    "embeddings": ConnectorType(
        name="embeddings",
        label="Embedding model",
        description="Turns knowledge (past fixes, runbooks, notes) into vectors stored with "
        "pgvector, e.g. Titan Text Embeddings V2 on Bedrock (directly or through LiteLLM).",
        config_model=EmbeddingsConfig,
        secret_fields=("api_key", *AWS_SECRETS),
        writes=False,
        test=_test_embeddings,
    ),
    "kubernetes": ConnectorType(
        runs_in="agent",
        name="kubernetes",
        label="Kubernetes",
        description="Pods, events, rollouts and container logs of one on-prem cluster, for the "
        "diagnosis agent. Use a read-only ClusterRole without access to Secrets.",
        config_model=KubernetesConfig,
        secret_fields=("token",),
        writes=False,
        test=_test_kubernetes,
    ),
}


# the agent adapters register their connector types here (app/agent/adapters/__init__.py)
import app.agent.adapters  # noqa: E402, F401
