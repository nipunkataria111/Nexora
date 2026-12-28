"""Catalogue -> action -> route coverage, as the start-up check sees it, plus a mutation check that the check can actually fail."""

from dataclasses import replace

from sqlalchemy import text

from nexus.api.main import create_app
from nexus.authz import startup
from nexus.authz.registry import load
from tests.api.conftest import settings


async def _app_and_registry(engine):
    async with engine.connect() as c:
        registry = await load(c)
    return create_app(settings(), engine=engine), registry


async def test_the_real_app_has_no_coverage_problems(engine):
    app, registry = await _app_and_registry(engine)
    assert startup.validate(registry, startup.collect_bindings(app)) == []


async def test_every_active_permission_is_enforced_or_documented(engine):
    _, registry = await _app_and_registry(engine)
    enforced = set().union(*(a.permissions for a in registry.actions.values() if a.status == "active"))
    for p in registry.permissions.values():
        if p.status == "active" and p.kind == "standard":
            assert p.code in enforced, f"{p.code} is active but no action requires it"
        else:
            assert p.status != "active" and p.status_reason or p.kind != "standard", f"{p.code} is neither enforced nor explained"


async def test_the_check_really_fails_when_coverage_breaks(engine):
    app, registry = await _app_and_registry(engine)
    bindings = startup.collect_bindings(app)
    # 1. a permission nobody requires any more
    victim = registry.action("workflow.delete")
    broken = replace(registry, actions={**registry.actions, victim.id: replace(victim, all_of=frozenset())})
    assert any("workflow:delete" in p for p in startup.validate(broken, bindings))
    # 2. a route naming an action that is not in the registry
    ghost = startup.Binding("GET", "/x", actions={"nope.nothing"}, has_principal=True)
    assert any("nope.nothing" in p for p in startup.validate(registry, [*bindings, ghost]))
    # 3. a route that authenticates but declares nothing
    unclassified = startup.Binding("GET", "/y", has_principal=True)
    assert any("UNCLASSIFIED" in p for p in startup.validate(registry, [*bindings, unclassified]))
    # 4. a route with no authentication that is not a probe
    open_route = startup.Binding("GET", "/z")
    assert any("no authenticated principal" in p for p in startup.validate(registry, [*bindings, open_route]))
    # 5. an action nothing uses
    lonely = replace(registry.action("workflow.read"), id="lonely.action")
    assert any(
        "lonely.action" in p
        for p in startup.validate(replace(registry, actions={**registry.actions, "lonely.action": lonely}), bindings)
    )


async def test_the_database_refuses_a_requirement_of_the_wrong_scope(engine):
    async with engine.connect() as c:
        try:
            await c.execute(
                text(
                    "insert into authz_action_requirements (action_id, permission_code, mode) values ('workflow.read', 'user:read', 'all')"
                )
            )
            raised = False
        except Exception as e:  # noqa: BLE001
            raised = "does not match action scope" in str(e)
        await c.rollback()
    assert raised


async def test_a_permission_that_is_not_active_must_carry_a_reason(engine):
    async with engine.connect() as c:
        try:
            await c.execute(text("update permissions set status = 'reserved', status_reason = null where code = 'workflow:read'"))
            raised = False
        except Exception as e:  # noqa: BLE001
            raised = "ck_permissions_status_reason" in str(e)
        await c.rollback()
    assert raised


async def test_the_permissions_an_api_key_may_never_hold_are_exactly_these(engine):
    async with engine.connect() as c:
        never = [
            r[0] for r in (await c.execute(text("select code from permissions where not api_key_allowed order by code"))).all()
        ]
    assert never == ["api_key:manage", "member:manage", "project:delete", "project:update", "role:assign"]
