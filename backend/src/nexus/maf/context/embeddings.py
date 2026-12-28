"""Optional semantic search: vectors from the ONE configured embedding model, through the same provider registry, credential
store and egress policy as chat models. Vectors are held in memory for the run (no vector store); a resumed run recomputes
them. Unset (the default) = no embedding call, ever.
"""

import time
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text

from nexus.application import usage_service
from nexus.domain.usage import CallUsage, Pricing, cost_of
from nexus.maf.middleware import RunFailureState
from nexus.maf.observability import RunObserver

log = structlog.get_logger()
_BATCH = 64


class Embedder:
    def __init__(
        self,
        client: Any,
        observer: RunObserver,
        llm_configuration_id: str,
        model: str,
        provider: str | None,
        pricing: Pricing | None,
        failure: RunFailureState,
    ) -> None:
        self._client, self._o, self._model, self._provider = client, observer, model, provider
        self._pricing, self._failure = pricing, failure
        self.identity = f"{llm_configuration_id}:{model}"

    async def embed(self, texts: Sequence[str], *, agent_id: str, step_key: str) -> tuple[list[list[float]], int | None]:
        """(vectors, provider-reported tokens). Each request is one `llm_call_usage` row for the requesting agent's step."""
        if self._failure.code:
            raise RuntimeError("embedding model unavailable")
        vectors: list[list[float]] = []
        total: int | None = 0
        for first in range(0, len(texts), _BATCH):
            t0, started = time.monotonic(), datetime.now(UTC)
            result = await self._client.get_embeddings(list(texts[first : first + _BATCH]))
            vectors += [list(e.vector) for e in result]
            tokens = (result.usage or {}).get("input_token_count")
            total = None if tokens is None or total is None else total + tokens
            await self._record(tokens, agent_id, step_key, started, int((time.monotonic() - t0) * 1000))
        return vectors, total

    async def _record(self, tokens: int | None, agent_id: str, step_key: str, started: datetime, duration: int) -> None:
        usage = CallUsage() if tokens is None else CallUsage(input_tokens=tokens, output_tokens=0, total_tokens=tokens)
        cost = cost_of(usage, self._pricing) if self._pricing else None
        try:
            async with self._o.engine.begin() as c:
                await usage_service.record_call(
                    c,
                    usage_service.CallRecord(
                        run_id=self._o.run_id,
                        project_id=self._o.project_id,
                        workflow_id=self._o.workflow_id,
                        agent_id=UUID(agent_id),
                        step_key=step_key,
                        run_attempt=self._o.attempt,
                        provider=self._provider,
                        model=self._model,
                        status="succeeded",
                        streamed=False,
                        usage=usage,
                        cost=cost,
                        error_code=None,
                        duration_ms=duration,
                        started_at=started,
                        finished_at=datetime.now(UTC),
                    ),
                )
        except Exception as e:  # noqa: BLE001 - a lost usage row is logged, never a failed retrieval
            log.error("embedding_usage_record_failed", run_id=str(self._o.run_id), error_type=type(e).__name__)


async def build_embedder(settings: Any, clients: Any, observer: RunObserver) -> Embedder | None:
    config_id, model = settings.context_retrieval_embedding_llm_configuration_id, settings.context_retrieval_embedding_model
    prepare = getattr(clients, "prepare_embedder", None)
    if not config_id or not model or prepare is None:
        return None
    try:
        failure = RunFailureState()  # an embedding failure stops semantic search, not the run
        client = await prepare(UUID(config_id), model, failure)
        async with observer.engine.connect() as c:
            provider = (
                await c.execute(text("select provider from llm_configurations where id = :i"), {"i": UUID(config_id)})
            ).scalar_one()
    except Exception as e:  # noqa: BLE001 - semantic search is optional
        log.warning("embedder_unavailable", run_id=str(observer.run_id), error_type=type(e).__name__)
        return None
    return Embedder(client, observer, config_id, model, provider, None, failure)
