"""Role x permission x route matrix, with EVERY expectation computed from the database (never a hand-written table).

The oracle is INDEPENDENT of the application code under test: it reads the requirement rows and role links with raw SQL and applies the plain rule
itself (all-of / any-of), so a bug in `Action.satisfied` or in how a route enforces cannot hide itself by being used on both sides.

Personas: every built-in role found in the DB, a role holding exactly ONE permission for every active permission (proves each permission
opens exactly what the registry says and nothing else), a role holding exactly the permissions of every multi-permission action, an approved
user with nothing, and a non-member. Each persona calls EVERY guarded route; the outcome must equal what the registry + the persona's role
permissions imply. `/me/capabilities` must say the same thing (the backend is the one authority the UI reads).
"""

import re
import uuid

import httpx
import pytest
from sqlalchemy import text

from nexus.api.main import create_app
from nexus.authz import startup
from nexus.infrastructure.secrets.stores import InMemorySecretStore
from tests.api.conftest import ISS, TENANT, Upstream, make_egress, purge_test_data, settings

SKIP_ROUTES = {
    "/api/v1/projects/{project_id}/runs/{run_id}/events/stream"
}  # server-sent events: never closes for an allowed caller
PROJECT_PATH_PARAM = "project_id"


def _fill(path: str, project_id: str) -> str:
    def one(m: re.Match) -> str:
        name = m.group(1)
        if name == PROJECT_PATH_PARAM:
            return project_id
        return "1" if name == "version" else str(uuid.uuid4())

    return re.sub(r"\{(\w+)\}", one, path)


class Oracle:
    """What the database says, read with raw SQL: action scope, its requirement rows, the permission catalogue."""

    def __init__(self, actions: dict[str, dict], permissions: dict[str, tuple[str, str]], platform_exception: set[str]):
        self.actions, self.permissions, self.platform_exception = actions, permissions, platform_exception

    def allowed(self, action_id: str, held: frozenset[str]) -> bool:
        a = self.actions[action_id]
        return a["all"] <= held and (not a["any"] or bool(a["any"] & held))

    def scope(self, action_id: str) -> str:
        return self.actions[action_id]["scope"]

    def is_platform_admin(self, system_perms: frozenset[str]) -> bool:
        return bool(self.platform_exception & system_perms)


async def read_oracle(conn) -> Oracle:
    actions = {
        r[0]: {"scope": r[1], "status": r[2], "all": set(), "any": set()}
        for r in (await conn.execute(text("select id, scope, status from authz_actions"))).all()
    }
    for aid, code, mode in (
        await conn.execute(text("select action_id, permission_code, mode from authz_action_requirements"))
    ).all():
        if mode in ("all", "any"):
            actions[aid][mode].add(code)
    for a in actions.values():
        a["all"], a["any"] = frozenset(a["all"]), frozenset(a["any"])
    perms = {r[0]: (r[1], r[2]) for r in (await conn.execute(text("select code, scope, status from permissions"))).all()}
    pe = {r[0] for r in (await conn.execute(text("select code from permissions where kind = 'platform_exception'"))).all()}
    return Oracle(actions, perms, pe)


class Persona:
    def __init__(self, name: str, user_id: str, sub: str, sys_perms: frozenset[str], project_perms: frozenset[str], member: bool):
        self.name, self.user_id, self.sub = name, user_id, sub
        self.sys_perms, self.project_perms, self.member = sys_perms, project_perms, member


@pytest.fixture
async def env(engine, issuer):
    s = settings().model_copy(update={"rate_limit_api_per_minute": 1_000_000, "rate_limit_api_burst": 1_000_000})
    app = create_app(s, engine=engine, key_provider=issuer, secret_store=InMemorySecretStore(), egress=make_egress(Upstream()))
    project, created_roles, created_users = str(uuid.uuid4()), [], []
    personas: list[Persona] = []
    async with app.router.lifespan_context(app):
        async with engine.connect() as c:
            oracle = await read_oracle(c)
        async with engine.begin() as c:
            await c.execute(text("insert into projects (id, name) values (:i, :n)"), {"i": project, "n": f"matrix-{project}"})
            roles = (await c.execute(text("select id, name, scope from roles where built_in and managed_by is null"))).all()
            role_perms = {
                rid: frozenset(
                    r[0]
                    for r in (
                        await c.execute(
                            text(
                                "select p.code from role_permissions rp join permissions p on p.id = rp.permission_id where rp.role_id = :r"
                            ),
                            {"r": rid},
                        )
                    ).all()
                )
                for rid, _n, _s in roles
            }

            async def make(name: str, role_id, scope: str | None, perms: frozenset[str]) -> None:
                uid, sub = str(uuid.uuid4()), f"matrix-{uuid.uuid4().hex[:10]}"
                created_users.append(uid)
                await c.execute(
                    text("insert into users (id, display_name, status) values (:i, :n, 'approved')"), {"i": uid, "n": name[:60]}
                )
                await c.execute(
                    text("insert into user_identities (user_id, issuer, subject, tenant_id) values (:u,:i,:s,:t)"),
                    {"u": uid, "i": ISS, "s": sub, "t": TENANT},
                )
                member = False
                if scope == "system":
                    await c.execute(
                        text("insert into system_role_assignments (user_id, role_id) values (:u,:r)"), {"u": uid, "r": role_id}
                    )
                elif scope == "project":
                    mid = str(uuid.uuid4())
                    await c.execute(
                        text("insert into project_memberships (id, project_id, user_id) values (:m,:p,:u)"),
                        {"m": mid, "p": project, "u": uid},
                    )
                    await c.execute(
                        text("insert into project_member_roles (membership_id, role_id, project_id) values (:m,:r,:p)"),
                        {"m": mid, "r": role_id, "p": project},
                    )
                    member = True
                personas.append(
                    Persona(
                        name,
                        uid,
                        sub,
                        perms if scope == "system" else frozenset(),
                        perms if scope == "project" else frozenset(),
                        member,
                    )
                )

            for rid, name, scope in roles:
                await make(f"built-in {name}", rid, scope, role_perms[rid])
            await make("nobody (approved, no role, no membership)", None, None, frozenset())

            async def custom(label: str, scope: str, codes: set[str]) -> None:
                rid = str(uuid.uuid4())
                created_roles.append(rid)
                await c.execute(
                    text("insert into roles (id, name, normalized_name, scope) values (:i,:n,:n,:s)"),
                    {"i": rid, "n": f"tst-matrix-{label}"[:100], "s": scope},
                )
                await c.execute(
                    text(
                        "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
                        "select :r, :s, id, :s from permissions where code = any(:c)"
                    ),
                    {"r": rid, "s": scope, "c": sorted(codes)},
                )
                await make(f"only {label}", rid, scope, frozenset(codes))

            for code, (scope, status) in sorted(oracle.permissions.items()):
                if status == "active":
                    await custom(code, scope, {code})
            for aid, a in sorted(oracle.actions.items()):
                if len(a["all"]) >= 2 and a["status"] == "active":
                    await custom(f"exactly {aid}", "system" if a["scope"] == "platform" else "project", set(a["all"]))
        bindings = [b for b in startup.collect_bindings(app) if len(b.actions) == 1 and b.path not in SKIP_ROUTES]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield {
                "client": client,
                "issuer": issuer,
                "oracle": oracle,
                "personas": personas,
                "bindings": bindings,
                "project": project,
            }
    await purge_test_data(engine, created_users, [project], created_roles)


def _expected(persona: Persona, action_id: str, oracle: Oracle) -> str:
    """'allow' | 'deny' (403) | 'hidden' (404) | 'any' (platform exception on a project it is not a member of: 404 means "no such row")."""
    if oracle.scope(action_id) == "platform":
        return "allow" if oracle.allowed(action_id, persona.sys_perms) else "deny"
    if oracle.is_platform_admin(persona.sys_perms):
        return "any"
    if not persona.member:
        return "hidden"
    return "allow" if oracle.allowed(action_id, persona.project_perms) else "deny"


async def test_every_persona_gets_exactly_what_the_registry_says_on_every_route(env):
    client, issuer, oracle = env["client"], env["issuer"], env["oracle"]
    assert len(env["bindings"]) > 100 and len(env["personas"]) > 50  # the matrix really is wide
    mismatches: list[str] = []
    capability_mismatches: list[str] = []
    for persona in env["personas"]:
        headers = {"Authorization": f"Bearer {issuer.token(persona.sub)}"}
        caps = (await client.get(f"/api/v1/me/capabilities?projectId={env['project']}", headers=headers)).json()
        for b in env["bindings"]:
            action_id = next(iter(b.actions))
            expected = _expected(persona, action_id, oracle)
            body = {} if b.method in ("POST", "PUT", "PATCH") else None
            r = await client.request(b.method, _fill(b.path, env["project"]), headers=headers, json=body)
            ok = {
                "allow": r.status_code
                != 403,  # 422/404/409/412 = it got past authorization (our probe bodies are deliberately empty)
                "deny": r.status_code == 403,
                "hidden": r.status_code == 404,
                "any": r.status_code != 403,
            }[expected]
            if not ok:
                mismatches.append(f"{persona.name} | {b.method} {b.path} [{action_id}] expected {expected}, got {r.status_code}")
            # what the UI is told must equal what the route did
            told = (
                caps["platform"] if oracle.scope(action_id) == "platform" else (caps["project"] or {}).get("actions", {})
            ).get(action_id)
            if expected in ("allow", "deny") and told != (expected == "allow"):
                capability_mismatches.append(f"{persona.name} | {action_id} capabilities say {told}, expected {expected}")
    assert not mismatches, "\n".join(mismatches[:40]) + f"\n({len(mismatches)} mismatches)"
    assert not capability_mismatches, "\n".join(capability_mismatches[:40]) + f"\n({len(capability_mismatches)} mismatches)"


async def test_platform_exception_holder_gets_every_project_action_in_a_project_they_are_not_in(env):
    admin = next(p for p in env["personas"] if env["oracle"].is_platform_admin(p.sys_perms))
    headers = {"Authorization": f"Bearer {env['issuer'].token(admin.sub)}"}
    caps = (await env["client"].get(f"/api/v1/me/capabilities?projectId={env['project']}", headers=headers)).json()
    project_actions = {aid for aid, a in env["oracle"].actions.items() if a["scope"] == "project" and a["status"] == "active"}
    assert project_actions and all(caps["project"]["actions"][a] for a in project_actions)
    assert (await env["client"].get(f"/api/v1/projects/{env['project']}", headers=headers)).status_code == 200


async def test_a_non_member_learns_nothing_from_capabilities(env):
    nobody = next(p for p in env["personas"] if p.name.startswith("nobody"))
    headers = {"Authorization": f"Bearer {env['issuer'].token(nobody.sub)}"}
    real = (await env["client"].get(f"/api/v1/me/capabilities?projectId={env['project']}", headers=headers)).json()
    missing = (await env["client"].get(f"/api/v1/me/capabilities?projectId={uuid.uuid4()}", headers=headers)).json()
    assert real["project"]["actions"] == {a: False for a in real["project"]["actions"]}
    assert set(real["project"]["actions"]) == set(missing["project"]["actions"]) and not any(
        missing["project"]["actions"].values()
    )
