"""The document (RAG) service key. The browser uploads attached documents straight to the RAG API, as the earlier .NET
backend's app did, so it needs the key. This knowingly reverses finding S-02: the key is app-wide, and every approved user
can read it. It is therefore never given to pending or suspended users or to project API keys."""

from fastapi import APIRouter, Depends, Request

from nexus.api.deps import Principal, authenticated_only
from nexus.api.schemas import ApiModel
from nexus.core.errors import DomainError, PermissionRequiredError

router = APIRouter(tags=["auth"])


class RagApiKeyOut(ApiModel):
    api_key: str


class RagUnavailableError(DomainError):
    code = "rag.unconfigured"
    status_hint = 503


@router.get("/auth/rag-api-key", response_model=RagApiKeyOut)
async def rag_api_key(request: Request, principal: Principal = Depends(authenticated_only)) -> RagApiKeyOut:
    """Responses carry `Cache-Control: no-store` (set for every response by the app). The key is never logged."""
    if principal.kind == "service":
        raise PermissionRequiredError("the document service key is only available to signed-in users")
    key = request.app.state.settings.rag_api_key.get_secret_value().strip()
    if not key:
        raise RagUnavailableError("the document service is not configured")
    return RagApiKeyOut(api_key=key)
