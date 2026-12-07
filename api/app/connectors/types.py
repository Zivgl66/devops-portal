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


@dataclass(frozen=True)
class ConnectorType:
    name: str
    label: str
    description: str
    config_model: type[BaseModel]
    secret_fields: tuple[str, ...]
    writes: bool
    test: Callable[[Settings, BaseModel, dict[str, str]], Awaitable[CheckResult]]

    def describe(self) -> dict[str, Any]:
        return {
            "type": self.name,
            "label": self.label,
            "description": self.description,
            "schema": self.config_model.model_json_schema(),
            "secret_fields": list(self.secret_fields),
            "writes": self.writes,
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
}
