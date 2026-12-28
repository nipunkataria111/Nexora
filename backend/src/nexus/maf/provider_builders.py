"""MAF chat-client builders: one per provider key of the domain registry (`nexus.domain.llm_providers.REGISTRY`).

Every builder returns an OFFICIAL MAF chat client (no custom ChatClient) whose provider SDK is handed an egress transport, so
no request can bypass EgressPolicy. The builder never reads the process environment: host, model and credential are always
passed explicitly (OLLAMA_HOST / OLLAMA_API_KEY / OPENAI_* / ANTHROPIC_* have no effect), and the transport strips any
credential header an SDK adds on its own. `assert_registry_matches()` is the start-up self-check that keeps the two halves of
the registry (domain descriptors, MAF builders) identical."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import httpx2
from agent_framework.ollama import OllamaChatClient, OllamaChatOptions, OllamaEmbeddingClient
from agent_framework.openai import OpenAIChatCompletionClient, OpenAIEmbeddingClient
from agent_framework_anthropic import AnthropicClient
from anthropic import AsyncAnthropic
from ollama import AsyncClient as OllamaAsyncClient
from openai import AsyncOpenAI

from nexus.domain.llm_providers import REGISTRY
from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.llm.transport import EgressTransport, EgressTransport2

SDK_PLACEHOLDER_KEY = "managed-by-transport"  # SDKs insist on a key argument; the transport strips it and adds the real one


@dataclass(frozen=True)
class ClientRequest:
    base_url: str
    model: str
    transport_policy: dict[str, Any]  # auth_header / auth_value (both None when keyless) / static_headers / on_failure
    egress: EgressPolicy
    timeout: float


def _anthropic(req: ClientRequest) -> Any:
    # The Anthropic SDK uses httpx2 and rejects httpx objects.
    claude = AsyncAnthropic(
        api_key=SDK_PLACEHOLDER_KEY,
        base_url=req.base_url,
        http_client=httpx2.AsyncClient(transport=EgressTransport2(req.egress, **req.transport_policy), timeout=req.timeout),
        max_retries=0,
        timeout=req.timeout,
    )
    return AnthropicClient(model=req.model, anthropic_client=claude)


def _openai_sdk(req: ClientRequest) -> AsyncOpenAI:
    http = httpx.AsyncClient(transport=EgressTransport(req.egress, **req.transport_policy), timeout=req.timeout)
    return AsyncOpenAI(
        api_key=SDK_PLACEHOLDER_KEY,
        base_url=req.base_url,
        http_client=http,  # type: ignore[arg-type]  # openai accepts httpx clients at run time (verified)
        max_retries=0,
        timeout=req.timeout,
    )


def _openai_chat_completions(req: ClientRequest) -> Any:
    # Azure OpenAI uses its v1 OpenAI-compatible endpoint (`…/openai/v1`) with the `api-key` header: same client.
    return OpenAIChatCompletionClient(model=req.model, async_client=_openai_sdk(req))


def _openai_embeddings(req: ClientRequest) -> Any:
    return OpenAIEmbeddingClient(model=req.model, async_client=_openai_sdk(req))


def declared_unsupported(options_type: Any) -> frozenset[str]:
    """The options a MAF connector's own options type declares not configurable (annotated `None`)."""
    found = set()
    for name, annotation in getattr(options_type, "__annotations__", {}).items():
        declared = getattr(annotation, "__forward_arg__", annotation)
        if declared is None or declared is type(None) or declared == "None":
            found.add(name)
    return frozenset(found)


class _OllamaChatClient(OllamaChatClient):
    """agent-framework-ollama forwards to the SDK options that its own `OllamaChatOptions` declares not configurable, and the
    SDK rejects them (MAF's Handoff orchestration sets one of them on every participant). Exactly those are dropped, as the
    connector declares them; every other option is passed on unchanged. tests/maf/test_provider_builders.py guards it."""

    _NOT_CONFIGURABLE = declared_unsupported(OllamaChatOptions)

    def _prepare_options(self, messages: Any, options: Any) -> dict[str, Any]:
        kept = {k: v for k, v in dict(options).items() if k not in self._NOT_CONFIGURABLE}
        return super()._prepare_options(messages, kept)


def _ollama(req: ClientRequest) -> Any:
    """`ollama.AsyncClient` is httpx-based and forwards extra kwargs to `httpx.AsyncClient`, so the egress transport drops in.
    `host` is ALWAYS explicit (OLLAMA_HOST is never consulted); OLLAMA_API_KEY, which the SDK would add as `authorization`,
    is stripped by the transport. No redirects, no environment proxies (a custom transport disables them; trust_env=False
    makes that explicit). Streaming is native (`/api/chat` NDJSON), scrubbed for in-band errors by the transport."""
    return _OllamaChatClient(model=req.model, client=_ollama_sdk(req))


def _ollama_embeddings(req: ClientRequest) -> Any:
    return OllamaEmbeddingClient(model=req.model, client=_ollama_sdk(req))


def _ollama_sdk(req: ClientRequest) -> OllamaAsyncClient:
    return OllamaAsyncClient(
        host=req.base_url,
        transport=EgressTransport(req.egress, **req.transport_policy),
        timeout=req.timeout,
        follow_redirects=False,
        trust_env=False,
    )


BUILDERS: dict[str, Callable[[ClientRequest], Any]] = {
    "anthropic": _anthropic,
    "openai_compatible": _openai_chat_completions,
    "azure_openai": _openai_chat_completions,
    "ollama": _ollama,
}

# providers with an embeddings API (Anthropic has none)
EMBEDDING_BUILDERS: dict[str, Callable[[ClientRequest], Any]] = {
    "openai_compatible": _openai_embeddings,
    "azure_openai": _openai_embeddings,
    "ollama": _ollama_embeddings,
}


def assert_registry_matches() -> None:
    """Start-up self-check: every provider the domain knows can be built, and nothing else can."""
    if set(BUILDERS) != set(REGISTRY):
        missing, extra = sorted(set(REGISTRY) - set(BUILDERS)), sorted(set(BUILDERS) - set(REGISTRY))
        raise RuntimeError(f"provider registry and MAF builders differ (no builder: {missing}; no descriptor: {extra})")


assert_registry_matches()
