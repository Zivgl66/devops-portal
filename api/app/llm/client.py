"""One place that decides how the portal reaches Claude (and the embedding model).

All three providers speak the Messages API, so callers use the same
`client.messages.create / .stream` code whichever is configured:

- litellm:   the LiteLLM proxy's Anthropic-compatible /v1/messages endpoint. The proxy maps
             PORTAL_LLM_MODEL (an alias) to Bedrock or anything else it routes to.
- anthropic: the Anthropic API directly.
- bedrock:   Amazon Bedrock directly (AWS credentials from the usual AWS chain);
             PORTAL_LLM_MODEL must then be a Bedrock ID such as anthropic.claude-opus-5-5.

Claude has no embeddings API, so embeddings go to the proxy's OpenAI-style /embeddings endpoint
(litellm provider + PORTAL_LLM_EMBEDDING_MODEL). Without it the knowledge base falls back to
Postgres full-text search.

Tests and local development point PORTAL_LLM_BASE_URL at scripts/fake_llm.py.
"""

import asyncio
import json
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from anthropic import AsyncAnthropic, AsyncAnthropicBedrockMantle, DefaultAsyncHttpxClient

from app.config import Settings

LLMClient = AsyncAnthropic | AsyncAnthropicBedrockMantle


def make_llm_client(settings: Settings, http_client: Any = None) -> LLMClient:
    """`http_client` is for tests (a DefaultAsyncHttpxClient with an in-process transport)."""
    key = settings.llm_api_key.get_secret_value() or None
    extra: dict[str, Any] = {"http_client": http_client} if http_client is not None else {}
    match settings.llm_provider:
        case "litellm":
            if not settings.llm_base_url:
                raise ValueError("PORTAL_LLM_BASE_URL is required for the litellm provider")
            return AsyncAnthropic(base_url=settings.llm_base_url, api_key=key, **extra)
        case "anthropic":
            # key=None lets the SDK fall back to ANTHROPIC_API_KEY or an `ant auth login` profile
            return AsyncAnthropic(api_key=key, **extra)
        case "bedrock":
            # on-prem there is no IRSA: keys from a Secret, else the usual AWS chain
            return AsyncAnthropicBedrockMantle(
                aws_region=settings.aws_region,
                aws_access_key=settings.aws_access_key_id.get_secret_value() or None,
                aws_secret_key=settings.aws_secret_access_key.get_secret_value() or None,
                aws_session_token=settings.aws_session_token.get_secret_value() or None,
                **extra,
            )


def test_http_client(transport: Any) -> Any:
    """An SDK-compatible HTTP client over a custom transport (tests only)."""
    return DefaultAsyncHttpxClient(transport=transport)


class EmbeddingError(Exception):
    pass


@dataclass(frozen=True)
class EmbeddingsSpec:
    """Where embeddings come from: an `embeddings` connector, or the llm settings as a fallback."""

    provider: Literal["litellm", "openai", "bedrock"]
    model: str
    base_url: str = ""
    api_key: str = ""
    dimensions: int = 0  # 0 = the model's default
    batch_size: int = 64
    aws_region: str = "us-east-1"
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_session_token: str = ""

    @classmethod
    def from_settings(cls, settings: Settings) -> "EmbeddingsSpec | None":
        """The pre-connector way: PORTAL_LLM_EMBEDDING_MODEL on the LiteLLM proxy."""
        if not settings.embeddings_configured:
            return None
        return cls(
            provider="litellm",
            model=settings.llm_embedding_model,
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key.get_secret_value(),
        )


class Embedder:
    """OpenAI-style /embeddings: the LiteLLM proxy (which can route to Bedrock Titan) or any
    OpenAI-compatible server."""

    def __init__(self, spec: EmbeddingsSpec, transport: httpx.AsyncBaseTransport | None = None):
        self.spec = spec
        self.model = spec.model
        self._http = httpx.AsyncClient(
            base_url=spec.base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {spec.api_key}"},
            timeout=60,
            transport=transport,
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for start in range(0, len(texts), max(1, self.spec.batch_size)):
            batch = texts[start : start + self.spec.batch_size]
            body: dict[str, Any] = {"model": self.model, "input": batch}
            if self.spec.dimensions:
                body["dimensions"] = self.spec.dimensions
            try:
                resp = await self._http.post("/embeddings", json=body)
                resp.raise_for_status()
                data = sorted(resp.json()["data"], key=lambda d: d["index"])
                out.extend(d["embedding"] for d in data)
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                raise EmbeddingError(str(exc)) from exc
        return out

    async def aclose(self) -> None:
        await self._http.aclose()


class BedrockEmbedder:
    """Amazon Bedrock directly (InvokeModel): Titan Text Embeddings V2 or Cohere Embed.

    Credentials: the keys in the connector's Secret if given (on-prem has no IRSA), else the
    usual AWS chain (env vars, profile, IAM Roles Anywhere credential process)."""

    def __init__(self, spec: EmbeddingsSpec, client: Any = None):
        import boto3

        self.spec = spec
        self.model = spec.model
        self._client = client or boto3.client(
            "bedrock-runtime",
            region_name=spec.aws_region,
            aws_access_key_id=spec.aws_access_key_id or None,
            aws_secret_access_key=spec.aws_secret_access_key or None,
            aws_session_token=spec.aws_session_token or None,
        )

    def _invoke(self, body: dict[str, Any]) -> dict[str, Any]:
        resp = self._client.invoke_model(
            modelId=self.model,
            body=json.dumps(body),
            contentType="application/json",
            accept="application/json",
        )
        return json.loads(resp["body"].read())

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        if self.model.startswith("cohere."):
            out: list[list[float]] = []
            for start in range(0, len(texts), min(96, max(1, self.spec.batch_size))):
                batch = texts[start : start + 96]
                data = self._invoke({"texts": batch, "input_type": "search_document"})
                out.extend(data["embeddings"])
            return out
        body_extra: dict[str, Any] = {"normalize": True}
        if self.spec.dimensions:
            body_extra["dimensions"] = self.spec.dimensions  # Titan V2: 256, 512 or 1024
        return [self._invoke({"inputText": t, **body_extra})["embedding"] for t in texts]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            return await asyncio.to_thread(self._embed_sync, texts)
        except Exception as exc:  # botocore errors, throttling, bad JSON
            raise EmbeddingError(f"{type(exc).__name__}: {exc}") from exc

    async def aclose(self) -> None:
        return None


AnyEmbedder = Embedder | BedrockEmbedder


def make_embedder(
    spec: EmbeddingsSpec | None, transport: httpx.AsyncBaseTransport | None = None
) -> AnyEmbedder | None:
    if spec is None or not spec.model:
        return None
    if spec.provider == "bedrock":
        return BedrockEmbedder(spec)
    return Embedder(spec, transport)
