"""LLM provider profiles and validation rules (pure). Protocol constants only; no deployment-specific values."""

import re

from nexus.core.errors import DomainError, ValidationFailedError
from nexus.domain.llm_providers import REGISTRY, ProviderDescriptor, get_descriptor, validate_base_url_for


class ProviderError(DomainError):
    """The upstream provider failed or answered with something unusable. Never carries the upstream body."""

    code = "provider.error"
    status_hint = 502

    def __init__(self, code: str = "provider.error") -> None:
        super().__init__("the provider request failed")
        self.code = code


# Compatibility view over the provider registry (domain/llm_providers.py): `ProviderProfile` and `PROFILES` keep their old names
# and attributes, but there is now ONE list of providers. Decision A-3 is superseded: Ollama is supported (keyless or keyed).
ProviderProfile = ProviderDescriptor
PROFILES: dict[str, ProviderDescriptor] = REGISTRY
_HEADER_NAME = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_SECRETISH = re.compile(r"(auth|token|secret|key|cookie|password|credential|signature)", re.I)
MAX_MODELS = 1000


def validate_provider(provider: str) -> ProviderDescriptor:
    return get_descriptor(provider)


# Anthropic's documented error `type` values (HTTP error bodies AND in-band stream `error` events) -> OUR stable failure codes.
# Anything unknown is an upstream fault. The upstream MESSAGE is never kept: only this code survives (see llm/transport.py).
ERROR_TYPE_CODES: dict[str, str] = {
    "invalid_request_error": "llm.bad_request",
    "request_too_large": "llm.bad_request",
    "authentication_error": "llm.auth_failed",
    "permission_error": "llm.auth_failed",
    "not_found_error": "llm.not_found",
    "rate_limit_error": "llm.rate_limited",
    "timeout_error": "llm.timeout",
    "api_error": "llm.upstream_error",
    "overloaded_error": "llm.upstream_error",
}
GENERIC_ERROR_MESSAGE = "the provider reported an error"


def code_for_error_type(error_type: object) -> str:
    return ERROR_TYPE_CODES.get(error_type, "llm.upstream_error") if isinstance(error_type, str) else "llm.upstream_error"


def validate_base_url(provider: str, base_url: str) -> None:
    """Provider-specific shape of the base URL (e.g. Anthropic's SDK appends `/v1/messages` itself, so a base URL ending in `/v1`
    would call `/v1/v1/messages` and fail late with a confusing 404): refuse it up front with the fix spelled out."""
    validate_base_url_for(get_descriptor(provider), base_url)


def validate_additional_headers(headers: dict[str, str]) -> dict[str, str]:
    """additional_headers are stored in plain JSON, so they may carry NON-secret values only."""
    for k, v in headers.items():
        if not _HEADER_NAME.match(k):
            raise ValidationFailedError(f"invalid header name '{k}'")
        if _SECRETISH.search(k):
            raise ValidationFailedError(f"header '{k}' looks like a credential; credentials go in the write-only apiKey")
        if len(v) > 512 or any(ord(c) < 32 for c in v):
            raise ValidationFailedError(f"invalid value for header '{k}'")
    return headers


def validate_models_path(path: str | None) -> str | None:
    if path is None:
        return None
    if (
        not path.startswith("/")
        or "://" in path
        or "\\" in path
        or ".." in path
        or len(path) > 256
        or any(ord(c) < 32 for c in path)
    ):
        raise ValidationFailedError("modelsPath must be a plain absolute path such as /v1/models")
    return path
