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

from typing import Any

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
            return AsyncAnthropicBedrockMantle(aws_region=settings.aws_region, **extra)


def test_http_client(transport: Any) -> Any:
    """An SDK-compatible HTTP client over a custom transport (tests only)."""
    return DefaultAsyncHttpxClient(transport=transport)


class EmbeddingError(Exception):
    pass


class Embedder:
    """The proxy's OpenAI-style embeddings endpoint."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.model = settings.llm_embedding_model
        self._http = httpx.AsyncClient(
            base_url=settings.llm_base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {settings.llm_api_key.get_secret_value()}"},
            timeout=30,
            transport=transport,
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            resp = await self._http.post("/embeddings", json={"model": self.model, "input": texts})
            resp.raise_for_status()
            data = sorted(resp.json()["data"], key=lambda d: d["index"])
            return [d["embedding"] for d in data]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise EmbeddingError(str(exc)) from exc

    async def aclose(self) -> None:
        await self._http.aclose()


def make_embedder(settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
    return Embedder(settings, transport) if settings.embeddings_configured else None
