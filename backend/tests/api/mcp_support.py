"""Shared harness of the MCP integration tests: the real API with the real MCP gateway, against real SDK servers on loopback."""

import contextlib
import uuid

import httpx
import pytest

from nexus.api.main import create_app
from nexus.infrastructure.egress import EgressPolicy
from nexus.maf.mcp_gateway import MafMcpGateway, mcp_limits
from tests.api.conftest import settings
from tests.api.test_tools_api import H, P
from tests.fakes.mcp_server import Catalogue, Effects, FaultProxy, serve

TOKEN = "mcp-tok-7c1e9b4a2f8d4c6e"
SCHEMA = {"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]}


def loopback_egress() -> EgressPolicy:
    return EgressPolicy(
        allowed_hosts=[], allow_local_http=True, max_response_bytes=1024 * 1024, connect_timeout=2, total_timeout=5
    )


def gateway(egress: EgressPolicy) -> MafMcpGateway:
    return MafMcpGateway(egress, mcp_limits(settings()))


@pytest.fixture
async def mcp_client(engine, issuer, secret_store):
    egress = loopback_egress()
    app = create_app(
        settings(), engine=engine, key_provider=issuer, secret_store=secret_store, egress=egress, mcp_gateway=gateway(egress)
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            yield c


class Remote:
    """A real MCP server whose definitions, answers and faults the test controls."""

    def __init__(self, catalogue: Catalogue, proxy: FaultProxy, effects: Effects, url: str) -> None:
        self.catalogue, self.proxy, self.effects, self.url = catalogue, proxy, effects, url


@contextlib.asynccontextmanager
async def remote(*tools: dict, token: str | None = None, fault: str | None = None):
    effects = Effects()
    catalogue = Catalogue(effects, *tools)
    proxy = FaultProxy(catalogue.app(), effects, token=token, fault=fault)
    async with serve(proxy) as url:
        yield Remote(catalogue, proxy, effects, url)


def wire(name: str = "act", **fields) -> dict:
    return {"name": name, "description": "does something", "inputSchema": SCHEMA} | fields


def integrations(world, project: str = "A") -> str:
    return f"/api/v1/projects/{P(world, project)}/integrations"


class Admin:
    """The project administrator working with integrations through the API."""

    def __init__(self, client, issuer, world, who: str = "quinn") -> None:
        self.c, self.world, self.headers = client, world, H(issuer, world, who)
        self.base = integrations(world)

    async def create(self, url: str, auth_type: str = "none", **fields) -> dict:
        body = {"name": f"srv-{uuid.uuid4().hex[:8]}", "url": url, "authType": auth_type, **fields}
        r = await self.c.post(self.base, json=body, headers=self.headers)
        assert r.status_code == 201, r.text
        return r.json()

    async def get(self, sid: str) -> dict:
        r = await self.c.get(f"{self.base}/{sid}", headers=self.headers)
        assert r.status_code == 200, r.text
        return r.json()

    async def post(self, path: str, expect: int = 200, **kw):
        r = await self.c.post(f"{self.base}/{path}", headers=self.headers, **kw)
        assert r.status_code == expect, r.text
        return r

    async def credential(self, sid: str, **value) -> None:
        """Connects this person's own account."""
        r = await self.c.put(f"{self.base}/{sid}/my-credential", json=value, headers=self.headers)
        assert r.status_code == 204, r.text

    async def sync(self, sid: str) -> dict:
        return (await self.post(f"{sid}/sync")).json()

    async def catalog(self, sid: str) -> dict[str, dict]:
        r = await self.c.get(f"{self.base}/{sid}/tools", headers=self.headers)
        assert r.status_code == 200, r.text
        return {t["remoteName"]: t for t in r.json()}

    async def approve(self, sid: str, entry: dict, expect: int = 200, **policy):
        body = {"definitionId": entry["current"]["id"], "effect": "external", **policy}
        return await self.post(f"{sid}/tools/{entry['id']}/approve", expect, json=body)

    async def activate(self, sid: str, entry: dict, expect: int = 200):
        return await self.post(f"{sid}/tools/{entry['id']}/activate", expect)

    async def ready_tool(self, sid: str, name: str, **policy) -> dict:
        """Synchronised, approved and activated."""
        await self.sync(sid)
        await self.approve(sid, (await self.catalog(sid))[name], **policy)
        await self.activate(sid, (await self.catalog(sid))[name])
        return (await self.catalog(sid))[name]
