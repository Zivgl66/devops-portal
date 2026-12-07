"""Builds the clients the app uses from the current connectors, and rebuilds them on change.

The API checks at most every CHECK_SECONDS whether the connectors changed (a hash of the Git
files plus the newest UI change), so every replica picks up an admin's edit within seconds; the
replica that made the edit rebuilds at once.
"""

import hashlib
import time
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.connectors import store
from app.connectors.types import EmbeddingsConfig, LlmConfig, embeddings_spec, llm_settings
from app.llm.client import EmbeddingsSpec, make_embedder, make_llm_client
from app.services.assistant import Assistant

CHECK_SECONDS = 10.0
AssistantFactory = Callable[[Settings, EmbeddingsSpec | None], Assistant]


def default_assistant(settings: Settings, spec: EmbeddingsSpec | None) -> Assistant:
    return Assistant(
        settings,
        make_llm_client(settings) if settings.llm_configured else None,
        make_embedder(spec),
    )


def pick_embeddings(connector: store.Resolved | None, llm: Settings) -> EmbeddingsSpec | None:
    """The `embeddings` connector, else the llm connector's embedding_model (fallback)."""
    if connector is not None:
        assert isinstance(connector.config, EmbeddingsConfig)
        return embeddings_spec(connector.config, connector.secrets)
    return EmbeddingsSpec.from_settings(llm)


def assistant_settings(base: Settings, connector: store.Resolved | None) -> Settings:
    if connector is None:  # no LLM: the assistant is off, lookups use full-text search
        return base.model_copy(update={"llm_provider": "litellm", "llm_base_url": ""})
    assert isinstance(connector.config, LlmConfig)
    return llm_settings(base, connector.config, connector.secrets)


class Runtime:
    def __init__(self, settings: Settings, factory: AssistantFactory | None = None) -> None:
        self.settings = settings
        self.factory = factory or default_assistant
        self.assistant = self.factory(assistant_settings(settings, None), None)
        self.connector: store.Resolved | None = None
        self.embeddings: store.Resolved | None = None
        self._fingerprint: str | None = None
        self._checked = 0.0

    def invalidate(self) -> None:
        self._checked = 0.0

    async def get_assistant(self, session: AsyncSession) -> Assistant:
        if self._fingerprint is not None and time.monotonic() - self._checked < CHECK_SECONDS:
            return self.assistant
        self._checked = time.monotonic()
        env = hashlib.sha256(repr(store.from_env(self.settings)).encode()).hexdigest()
        fingerprint = "|".join(
            (store.git_fingerprint(self.settings), await store.db_fingerprint(session), env)
        )
        if fingerprint != self._fingerprint:
            connectors = await store.load_all(session, self.settings)
            self.connector = store.pick(connectors, "llm")
            self.embeddings = store.pick(connectors, "embeddings")
            llm = assistant_settings(self.settings, self.connector)
            old = self.assistant
            self.assistant = self.factory(llm, pick_embeddings(self.embeddings, llm))
            self._fingerprint = fingerprint
            if old.embedder is not None:
                await old.embedder.aclose()
        return self.assistant

    async def aclose(self) -> None:
        if self.assistant.embedder is not None:
            await self.assistant.embedder.aclose()
