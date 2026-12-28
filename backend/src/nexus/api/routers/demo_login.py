"""Local demo sign-in. This router is added to the application only when the demo identity exists (nexus.api.main), so the route
does not exist in any other configuration."""

import ipaddress

from fastapi import APIRouter, Depends, Request

from nexus.api.deps import public_marker
from nexus.api.schemas import ApiModel
from nexus.core.errors import PermissionRequiredError
from nexus.infrastructure.auth.demo import TOKEN_LIFETIME_SECONDS

router = APIRouter(tags=["auth"])


class DemoLoginOut(ApiModel):
    access_token: str
    expires_in: int


def _from_this_machine(request: Request) -> bool:
    try:
        return request.client is not None and ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
        return False


@router.post("/auth/demo-login", response_model=DemoLoginOut, dependencies=[Depends(public_marker)])
async def demo_login(request: Request) -> DemoLoginOut:
    """A one-hour token for the demo user. Only for a caller on the machine the API runs on."""
    if not _from_this_machine(request):
        raise PermissionRequiredError("the demo sign-in is only available on the machine the API runs on")
    return DemoLoginOut(access_token=request.app.state.demo.issue(), expires_in=TOKEN_LIFETIME_SECONDS)
