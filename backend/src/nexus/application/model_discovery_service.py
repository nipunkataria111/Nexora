"""Live model discovery: which models a provider connection offers and each one's context capacity. Nothing is stored here;
an agent keeps the capacity of the model it uses (`agents.model_context_tokens`).

Plain HTTP through EgressPolicy (the API process never imports MAF). A capacity the provider does not report stays unknown:
nothing is guessed and there is no table of model limits."""

import json
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application.llm_service import _request
from nexus.application.ports import CredentialCipher
from nexus.core.errors import DomainError, ValidationFailedError
from nexus.domain.llm import ProviderError
from nexus.domain.llm_providers import REGISTRY, get_descriptor
from nexus.domain.model_discovery import PARSERS, ModelListing, parse_ollama_show
from nexus.infrastructure.egress import EgressLimitError, EgressPolicy


async def _listing(
    conn: AsyncConnection, cipher: CredentialCipher, egress: EgressPolicy, cfg_id: UUID
) -> tuple[list[ModelListing], str, str, dict[str, str]]:
    r, headers, url = await _request(conn, cipher, egress, cfg_id)
    discovery = get_descriptor(r["provider"]).discovery
    try:
        resp = await egress.fetch("GET", url, headers=headers)
    except EgressLimitError:
        raise ProviderError("provider.unreachable") from None
    if not 200 <= resp.status < 300:
        raise ProviderError("provider.rejected")
    return PARSERS[discovery](resp.body), discovery, r["base_url"], headers


async def list_models(
    conn: AsyncConnection, cipher: CredentialCipher, egress: EgressPolicy, cfg_id: UUID
) -> list[dict[str, Any]]:
    """What the provider offers now. `context_tokens` is filled where the listing itself reports it."""
    listings, *_ = await _listing(conn, cipher, egress, cfg_id)
    return [
        {"model_id": m.model_id, "display_name": m.display_name, "context_tokens": m.context_tokens}
        for m in sorted(listings, key=lambda m: m.model_id)
    ]


async def context_capacity(
    conn: AsyncConnection, cipher: CredentialCipher, egress: EgressPolicy, cfg_id: UUID, model_id: str
) -> int | None:
    """The selected model's context capacity, or None when the provider does not report it. A model the provider does not
    offer is refused."""
    listings, discovery, base_url, headers = await _listing(conn, cipher, egress, cfg_id)
    model = next((m for m in listings if m.model_id == model_id), None)
    if model is None:
        raise ValidationFailedError("the selected model is not offered by this provider")
    if model.context_tokens is not None or discovery != "ollama_tags":
        return model.context_tokens
    try:  # Ollama versions whose listing has no context length report it per model
        resp = await egress.fetch(
            "POST",
            base_url.rstrip("/") + "/api/show",
            headers={**headers, "Content-Type": "application/json"},
            content=json.dumps({"model": model_id}).encode(),
        )
        return parse_ollama_show(resp.body) if 200 <= resp.status < 300 else None
    except (EgressLimitError, DomainError):
        return None


async def agent_options(conn: AsyncConnection) -> list[dict[str, Any]]:
    """The connections an agent author may choose from: no credential, no header, no full URL (only the host, so two
    connections of one provider can be told apart)."""
    rows = (await conn.execute(text("select id, name, provider, base_url from llm_configurations order by name"))).mappings()
    out = []
    for r in rows:
        d = REGISTRY.get(r["provider"])
        out.append(
            {
                "id": r["id"],
                "name": r["name"],
                "provider": r["provider"],
                "provider_display_name": d.display_name if d else r["provider"],
                "endpoint_host": urlsplit(r["base_url"] or "").netloc.rsplit("@", 1)[-1],
                "requires_context_budget": bool(d and d.requires_agent_context_budget),
            }
        )
    return out
