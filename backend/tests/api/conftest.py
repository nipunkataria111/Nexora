"""API test harness: locally generated RSA issuer (no real Entra), committed throw-away fixture data, ASGI client."""

import inspect
import time
import uuid
from dataclasses import dataclass

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text

from nexus.api.main import create_app
from nexus.application import model_discovery_service
from nexus.core.config import Settings, get_settings
from nexus.core.errors import ValidationFailedError
from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.secrets.stores import InMemorySecretStore
from tests.integration.db_helpers import make_engine

ISS, AUD, TENANT = "https://login.test/tenant-1/v2.0", "api://nexus-test", "tenant-1"
# Every built-in project role: what a test assigns a workflow to when visibility is not what it is testing (ids are deterministic).
PROJECT_ROLE_IDS = [
    str(uuid.uuid5(uuid.UUID("6b1e2c53-0f4a-4d57-9b8e-3a5d1c7e9f20"), f"role:project:{n}"))
    for n in ("project_admin", "project_builder", "project_operator", "project_approver", "project_viewer")
]
# The phase every test project starts with, so a workflow can be created without a test caring about phases: it carries the same roles
# the tests used to assign to each workflow. A module about phases themselves sets WORLD_WITHOUT_PHASES = True to start empty.
DEFAULT_PHASE = "tst-default"


NO_PHASE = "00000000-0000-0000-0000-00000000f00d"  # `phaseId` in a world without phases: see _workflows_without_a_phase


def phase_of(world, k: str = "A") -> str:
    """The id of the default phase of project A or B (what `phaseId` of a new workflow is in most tests)."""
    return world.ids["phases"].get(k, NO_PHASE)


# Throw-away keyring for the test suite only (a fixed, obviously-fake 32-byte key: base64 of 32 x "t").
TEST_CREDENTIAL_KEYS = "test-k1:dHR0dHR0dHR0dHR0dHR0dHR0dHR0dHR0dHR0dHR0dHQ="


class Issuer:
    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.other = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def signing_key(self, token: str):
        return self.key.public_key()

    def token(self, subject: str, *, key=None, alg: str = "RS256", **over) -> str:
        now = int(time.time())
        claims = {
            "iss": ISS,
            "aud": AUD,
            "tid": TENANT,
            "oid": subject,
            "scp": "access_as_user",
            "name": f"user {subject[:6]}",
            "iat": now,
            "nbf": now - 5,
            "exp": now + 600,
            **over,
        }
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(claims, key or self.key, algorithm=alg)


@dataclass
class World:
    ids: dict
    subs: dict


def settings() -> Settings:
    s = get_settings()
    return Settings(
        _env_file=None,
        environment="test",
        database_host=s.database_host,
        database_port=s.database_port,
        database_name=s.database_name,
        database_user=s.database_user,
        database_password=s.database_password,
        auth_mode="local-dev",
        entra_tenant_allowlist=TENANT,
        entra_audience=AUD,
        entra_issuer=ISS,
        entra_required_scope="access_as_user",
        credential_encryption_keys=TEST_CREDENTIAL_KEYS,
        run_summary_enabled=False,  # these tests are about running; summaries have their own (tests/integration/test_run_summary_live.py)
    )


@pytest.fixture
def issuer() -> Issuer:
    return Issuer()


@pytest.fixture
async def engine():
    e = make_engine(10)
    yield e
    await e.dispose()


class Upstream:
    """Fake LLM provider behind the egress policy (MockTransport). Records every request that reaches it."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.responder = lambda req: httpx.Response(200, json={"data": [{"id": "m1"}, {"id": "m2", "display_name": "M Two"}]})

    async def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        res = self.responder(req)
        return await res if inspect.isawaitable(res) else res


LLM_HOST = "llm.vendor.example"
TOOL_HOST = "tools.vendor.example"
PUBLIC_IP = "93.184.216.34"


def make_egress(upstream: Upstream, resolver=None) -> EgressPolicy:
    async def public(host, port):
        return [PUBLIC_IP]

    return EgressPolicy(
        allowed_hosts=[LLM_HOST, TOOL_HOST],
        resolver=resolver or public,
        max_response_bytes=100_000,
        connect_timeout=1.0,
        total_timeout=3.0,
        transport=httpx.MockTransport(upstream.handle),
    )


def stub_capacity(monkeypatch, cfg_id: str, capacity: int = 128_000, offered: set[str] | None = None) -> None:
    """A seeded configuration has no real endpoint or key: discovery answers `capacity` for its models. Discovery itself is
    tested over HTTP in test_llm_configurations and test_ollama_api."""
    real = model_discovery_service.context_capacity

    async def capacity_of(conn, cipher, egress, configuration_id, model_id):
        if str(configuration_id) == cfg_id:
            if offered is not None and model_id not in offered:
                raise ValidationFailedError("the selected model is not offered by this provider")
            return capacity
        return await real(conn, cipher, egress, configuration_id, model_id)

    monkeypatch.setattr(model_discovery_service, "context_capacity", capacity_of)


@pytest.fixture
def upstream() -> Upstream:
    return Upstream()


@pytest.fixture
def secret_store() -> InMemorySecretStore:
    return InMemorySecretStore()


@pytest.fixture
async def client(engine, issuer, secret_store, upstream, request):
    app = create_app(settings(), engine=engine, key_provider=issuer, secret_store=secret_store, egress=make_egress(upstream))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            if getattr(request.module, "WORLD_WITHOUT_PHASES", False):
                _create_outside_phases(c, engine)
            yield c


def _create_outside_phases(client, engine) -> None:
    """For a module that sets WORLD_WITHOUT_PHASES (it is about the phases themselves, so the world has none): a workflow created with
    `phase_of(world)` is made inside a phase that exists only for that request, so it ends up in no phase, free to be bound by hand."""
    post = client.post

    async def post_creating_outside_phases(url, *args, **kw):
        body = kw.get("json")
        if not (isinstance(body, dict) and body.get("phaseId") == NO_PHASE):
            return await post(url, *args, **kw)
        project = url.split("/projects/")[1].split("/")[0]
        temp = str(uuid.uuid4())
        async with engine.begin() as c:
            await c.execute(
                text("insert into project_phases (id, project_id, name, position) values (:i, :p, :n, 100000)"),
                {"i": temp, "p": project, "n": f"tmp-{temp}"},
            )
        try:
            return await post(url, *args, **{**kw, "json": {**body, "phaseId": temp}})
        finally:
            async with engine.begin() as c:
                await c.execute(text("delete from project_phases where id = :i"), {"i": temp})

    client.post = post_creating_outside_phases


async def _role(c, name: str, scope: str) -> str:
    return (
        await c.execute(text("select id from roles where name=:n and scope=:s and built_in"), {"n": name, "s": scope})
    ).scalar_one()


@pytest.fixture
async def world(engine, request):
    u = {
        n: str(uuid.uuid4())
        for n in (
            "alice",
            "bob",
            "carol",
            "dave",
            "erin",
            "frank",
            "sysadm",
            "sysadm2",
            "useradm",
            "quinn",
            "roleman",
            "assigner",
            "target",
            "builder",
        )
    }
    subs = {n: f"oid-{n}-{uuid.uuid4().hex[:8]}" for n in u}
    p = {"A": str(uuid.uuid4()), "B": str(uuid.uuid4())}
    custom, sys_custom, assign_custom = (str(uuid.uuid4()) for _ in range(3))
    status = {"dave": "pending"}
    async with engine.begin() as c:
        for n, uid in u.items():
            await c.execute(
                text("insert into users (id, display_name, status) values (:i, :n, :s)"),
                {"i": uid, "n": n, "s": status.get(n, "approved")},
            )
            await c.execute(
                text("insert into user_identities (user_id, issuer, subject, tenant_id) values (:u,:i,:s,:t)"),
                {"u": uid, "i": ISS, "s": subs[n], "t": TENANT},
            )
        for k, pid in p.items():
            await c.execute(text("insert into projects (id, name) values (:i, :n)"), {"i": pid, "n": f"proj-{k}-{pid}"})
        # custom project role WITHOUT project:read (only agent:read)
        await c.execute(
            text("insert into roles (id, name, normalized_name, scope) values (:i,'narrow','narrow','project')"), {"i": custom}
        )
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
                "select :r, 'project', id, 'project' from permissions where code='agent:read'"
            ),
            {"r": custom},
        )
        await c.execute(
            text("insert into roles (id, name, normalized_name, scope) values (:i,'rolemgr','rolemgr','system')"),
            {"i": sys_custom},
        )
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
                "select :r, 'system', id, 'system' from permissions where code in ('role:manage','role:read','permission:read')"
            ),
            {"r": sys_custom},
        )
        await c.execute(
            text("insert into roles (id, name, normalized_name, scope) values (:i,'assigner','assigner','project')"),
            {"i": assign_custom},
        )
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
                "select :r, 'project', id, 'project' from permissions where code in ('role:assign','project:read','member:read')"
            ),
            {"r": assign_custom},
        )
        viewer, admin = await _role(c, "project_viewer", "project"), await _role(c, "project_admin", "project")
        builder_role = await _role(c, "project_builder", "project")
        sysadmin, useradmin = await _role(c, "system_admin", "system"), await _role(c, "user_admin", "system")
        members = [
            ("alice", "A", viewer, "active"),
            ("bob", "B", viewer, "active"),
            ("erin", "A", viewer, "suspended"),
            ("frank", "A", custom, "active"),
            ("quinn", "A", admin, "active"),
            ("assigner", "A", assign_custom, "active"),
            ("target", "A", viewer, "active"),
            ("builder", "A", builder_role, "active"),
        ]
        for n, k, role, st in members:
            mid = str(uuid.uuid4())
            await c.execute(
                text("insert into project_memberships (id, project_id, user_id, status) values (:m,:p,:u,:s)"),
                {"m": mid, "p": p[k], "u": u[n], "s": st},
            )
            await c.execute(
                text("insert into project_member_roles (membership_id, role_id, project_id) values (:m,:r,:p)"),
                {"m": mid, "r": role, "p": p[k]},
            )
        for n, role in (("sysadm", sysadmin), ("sysadm2", sysadmin), ("useradm", useradmin), ("roleman", sys_custom)):
            await c.execute(text("insert into system_role_assignments (user_id, role_id) values (:u,:r)"), {"u": u[n], "r": role})
    phases: dict[str, str] = {}
    if not getattr(request.module, "WORLD_WITHOUT_PHASES", False):
        async with engine.begin() as c:
            for k, pid in p.items():
                phases[k] = str(uuid.uuid4())
                await c.execute(
                    text(
                        "insert into project_phases (id, project_id, name, position, role_restricted) "
                        "values (:i, :p, :n, 1, true)"
                    ),
                    {"i": phases[k], "p": pid, "n": DEFAULT_PHASE},
                )
                for role_id in PROJECT_ROLE_IDS:
                    await c.execute(
                        text("insert into project_phase_roles (phase_id, project_id, role_id) values (:i, :p, :r)"),
                        {"i": phases[k], "p": pid, "r": role_id},
                    )
    yield World({"users": u, "projects": p, "phases": phases, "custom_roles": [custom, sys_custom, assign_custom]}, subs)
    await purge_test_data(engine, list(u.values()), list(p.values()), [custom, sys_custom, assign_custom])


async def purge_test_data(engine, user_ids: list[str], project_ids: list[str], role_ids: list[str]) -> None:
    """Remove ONLY rows created by this harness. Order matters: assigned_by/approved_by FKs have no cascade."""
    async with engine.begin() as c:
        jit = [r[0] for r in (await c.execute(text("select user_id from user_identities where issuer = :i"), {"i": ISS})).all()]
        users = list({*user_ids, *map(str, jit)})
        made = [r[0] for r in (await c.execute(text("select id from projects where created_by = any(:u)"), {"u": users})).all()]
        project_ids = list({*project_ids, *map(str, made)})  # projects created through the API by harness users
        # API keys of those projects: their service users and per-key roles go with them
        keys = [
            str(r[0])
            for r in (await c.execute(text("select id from api_keys where project_id = any(:p)"), {"p": project_ids})).all()
        ]
        svc = [
            r[0]
            for r in (
                await c.execute(
                    text("select user_id from user_identities where issuer = 'nexus:api-key' and subject = any(:k)"), {"k": keys}
                )
            ).all()
        ]
        users = list({*users, *map(str, svc)})
        role_ids = [
            *role_ids,
            *[
                str(r[0])
                for r in (
                    await c.execute(text("select id from roles where name = any(:n)"), {"n": [f"apikey-{k}" for k in keys]})
                ).all()
            ],
        ]
        await c.execute(text("delete from api_keys where project_id = any(:p)"), {"p": project_ids})
        await c.execute(
            text("delete from system_role_assignments where user_id = any(:u) or assigned_by = any(:u)"), {"u": users}
        )
        await c.execute(text("update project_member_roles set assigned_by = null where assigned_by = any(:u)"), {"u": users})
        await c.execute(text("update project_memberships set added_by = null where added_by = any(:u)"), {"u": users})
        await c.execute(text("update users set approved_by = null where approved_by = any(:u)"), {"u": users})
        await c.execute(text("delete from runs where project_id = any(:p)"), {"p": project_ids})  # children cascade
        await c.execute(text("update workflows set published_version_id = null where project_id = any(:p)"), {"p": project_ids})
        await c.execute(
            text("delete from workflows where project_id = any(:p)"), {"p": project_ids}
        )  # steps/edges/versions cascade
        await c.execute(text("delete from agent_skills where project_id = any(:p)"), {"p": project_ids})
        await c.execute(text("update skills set current_version_id = null where created_by = any(:u)"), {"u": users})
        for scope in ("agent_copy", "library"):  # copies reference their source, so they go first; versions/files cascade
            await c.execute(text("delete from skills where scope = :s and created_by = any(:u)"), {"s": scope, "u": users})
        for table in ("secret_refs", "llm_configurations", "agents", "tools", "skills", "workflows", "projects"):
            for col in ("created_by", "updated_by"):
                if table == "secret_refs" and col == "updated_by":
                    continue
                await c.execute(text(f"update {table} set {col} = null where {col} = any(:u)"), {"u": users})  # noqa: S608
        await c.execute(text("delete from agent_tools where project_id = any(:p)"), {"p": project_ids})
        await c.execute(text("delete from agents where project_id = any(:p)"), {"p": project_ids})
        await c.execute(text("delete from tools where project_id = any(:p)"), {"p": project_ids})
        for table in ("mcp_tool_definitions", "mcp_catalog_tools", "mcp_credentials", "mcp_servers"):  # tools referred to them
            await c.execute(text(f"delete from {table} where project_id = any(:p)"), {"p": project_ids})  # noqa: S608
        await c.execute(text("delete from secret_refs where project_id = any(:p)"), {"p": project_ids})
        await c.execute(text("delete from project_memberships where project_id = any(:p)"), {"p": project_ids})
        await c.execute(text("delete from projects where id = any(:p)"), {"p": project_ids})
        await c.execute(text("delete from users where id = any(:u)"), {"u": users})
        await c.execute(
            text("delete from roles where not built_in and (id = any(:r) or name like 'tst-%' or name = 'apikey-forged')"),
            {"r": role_ids},
        )
