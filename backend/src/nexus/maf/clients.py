"""Provider chat clients, built from llm_configurations + the credential encrypted in the database (decrypted only
here), always over the egress-pinned transport.

Supported providers are exactly the keys of the provider registry (`nexus.domain.llm_providers`), each built by its official
MAF client in `nexus.maf.provider_builders`: Anthropic (Messages API), OpenAI-compatible and Azure OpenAI (Chat Completions;
Azure via its v1 endpoint), and Ollama (`OllamaChatClient`). Every request goes through the egress-pinned transport and the
SDK's own credential is stripped. API keys never appear in specs, snapshots, logs or exceptions; a keyless configuration
(allowed only where the provider's auth is optional) sends none."""

from collections.abc import Callable, Iterable
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application.llm_service import load_api_key
from nexus.application.ports import CredentialCipher
from nexus.domain.llm_providers import REGISTRY
from nexus.infrastructure.egress import EgressPolicy
from nexus.maf.agents import AgentSpec
from nexus.maf.middleware import RunFailureState
from nexus.maf.provider_builders import BUILDERS, EMBEDDING_BUILDERS, ClientRequest
from nexus.maf.workflow import RunTerminatedError

SUPPORTED_PROVIDERS = frozenset(BUILDERS)  # compatibility name: derived from the ONE registry, never maintained by hand


class ProviderClients:
    """Implements the worker's ClientProvider: resolve everything async up front, hand AgentFactory a sync lookup."""

    def __init__(self, engine: AsyncEngine, cipher: CredentialCipher, egress: EgressPolicy, *, request_timeout: float) -> None:
        self._e, self._cipher, self._egress, self._timeout = engine, cipher, egress, request_timeout

    async def prepare(self, specs: Iterable[AgentSpec], state: RunFailureState) -> Callable[[AgentSpec], Any]:
        built: dict[tuple[str, str], Any] = {}
        for spec in specs:
            key = (spec.resolved.llm_configuration_id, spec.resolved.model_id)
            if key not in built:
                built[key] = await self._build(UUID(key[0]), key[1], state)
        return lambda spec: built[(spec.resolved.llm_configuration_id, spec.resolved.model_id)]

    async def prepare_embedder(self, cfg_id: UUID, model: str, state: RunFailureState) -> Any:
        """An embedding client for one configuration, built exactly as chat clients are (credential, headers, egress)."""
        return await self._build(cfg_id, model, state, EMBEDDING_BUILDERS)

    async def _build(self, cfg_id: UUID, model: str, state: RunFailureState, builders: Any = BUILDERS) -> Any:
        async with self._e.connect() as c:
            row = (
                await c.execute(
                    text(
                        "select l.provider, l.base_url, l.api_key_header, l.api_key_prefix, l.additional_headers, "
                        "l.request_timeout_seconds from llm_configurations l where l.id = :i"
                    ),
                    {"i": cfg_id},
                )
            ).first()
            if row is None:
                raise RunTerminatedError("llm.config_missing")
            provider, base_url, header, prefix, extra, own_timeout = row
            if provider not in SUPPORTED_PROVIDERS:
                raise RunTerminatedError("llm.provider_unsupported")
            try:  # the key comes ONLY from the database (never the environment): missing, undecryptable or no cipher = no run
                key = await load_api_key(c, self._cipher, cfg_id)
            except Exception:  # noqa: BLE001 - nothing about the failure (or the key) is exposed
                raise RunTerminatedError("llm.secret_unavailable") from None
        egress, timeout = self._egress, self._timeout
        if own_timeout:  # slow self-hosted models / cold starts; bounded by the operator ceiling
            try:
                egress, timeout = egress.with_total_timeout(float(own_timeout)), float(own_timeout)
            except ValueError:
                raise RunTerminatedError("llm.config_invalid") from None
        return build_chat_client(
            provider=provider,
            base_url=base_url,
            model=model,
            api_key=key,
            header=header,
            prefix=prefix,
            extra_headers=extra,
            egress=egress,
            timeout=timeout,
            on_failure=state.fail,
            builders=builders,
        )


def build_chat_client(
    *,
    provider: str,
    base_url: str,
    model: str,
    api_key: str | None,
    header: str | None,
    prefix: str | None,
    extra_headers: dict[str, str] | None,
    egress: EgressPolicy,
    timeout: float,
    on_failure: Callable[[str], None],
    builders: dict[str, Callable[..., Any]] = BUILDERS,
) -> Any:
    """The ONE place a provider chat client is built. The worker AND the operator validation tool use it, so what a person
    validates against the real API is exactly what runs in production. The key lives only inside the transport; every request
    goes through `egress`; the SDK never retries; provider errors are scrubbed and mapped to stable codes sent to `on_failure`."""
    builder, d = builders.get(provider), REGISTRY.get(provider)
    if builder is None or d is None:
        raise RunTerminatedError("llm.provider_unsupported")
    if api_key is None and d.auth == "required":
        raise RunTerminatedError("llm.secret_unavailable")
    policy = {
        "auth_header": (header or d.auth_header) if api_key is not None else None,
        "auth_value": f"{prefix if prefix is not None else d.auth_prefix}{api_key}" if api_key is not None else None,
        "static_headers": {**(extra_headers or {}), **d.static_headers},
        "on_failure": on_failure,
    }
    return builder(ClientRequest(base_url=base_url, model=model, transport_policy=policy, egress=egress, timeout=timeout))
