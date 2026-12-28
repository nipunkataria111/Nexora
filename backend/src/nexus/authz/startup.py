"""Catalogue -> action -> route coverage, checked when the app starts and by the tests (same function).

A route is classified by what it depends on:
  * `require_action(...)`        carries `authz_action`
  * `declares_actions(...)`      the route authorizes inline through the engine and says which actions
  * `authenticated_only()`       explicitly any approved signed-in user, no permission
  * no principal at all          only the health probes
Anything else is UNCLASSIFIED and the application refuses to start. Every ACTIVE standard permission must be required by at least one active,
bound action; everything else must be `reserved`/`deprecated` with a written reason or be enforced by the engine itself (its `kind`).
"""

from collections.abc import Iterator
from dataclasses import dataclass, field

from nexus.authz.engine import DOCUMENT_ACTIONS, PLATFORM_ADMIN_ACTION, PROJECT_GOVERN_ACTION, WORKFLOW_VIEW_ALL_ACTION
from nexus.authz.registry import Registry

PUBLIC_PREFIXES = ("/health",)  # liveness/readiness probes: no principal by design
# actions enforced outside a route (the invariants, tool execution during a run, workflow visibility, screens of another service)
ENGINE_BOUND_ACTIONS = frozenset(
    {PLATFORM_ADMIN_ACTION, PROJECT_GOVERN_ACTION, "tool.execute", WORKFLOW_VIEW_ALL_ACTION, *DOCUMENT_ACTIONS}
)


@dataclass
class Binding:
    method: str
    path: str
    actions: set[str] = field(default_factory=set)
    declared: set[str] = field(default_factory=set)
    authn_only: bool = False
    has_principal: bool = False
    public: bool = False


def _walk(dependant, b: Binding) -> None:
    for d in dependant.dependencies:
        call = d.call
        if hasattr(call, "authz_action"):
            b.actions.add(call.authz_action)
        if hasattr(call, "authz_declared"):
            b.declared |= set(call.authz_declared)
        if getattr(call, "authz_authn_only", False):
            b.authn_only = True
        if getattr(call, "authz_public", False):
            b.public = True
        if getattr(call, "authz_principal", False):
            b.has_principal = True
        _walk(d, b)


def iter_route_contexts(app) -> Iterator[tuple[str, set[str], object]]:
    """(path, methods, dependant) for every API route, including routers added with include_router."""
    for r in app.routes:
        if hasattr(r, "dependant") and hasattr(r, "methods") and not hasattr(r, "effective_route_contexts"):
            yield r.path, set(r.methods), r.dependant
        elif hasattr(r, "effective_route_contexts"):
            for c in r.effective_route_contexts():
                yield c.path, set(c.methods), c.dependant


def collect_bindings(app) -> list[Binding]:
    out: list[Binding] = []
    for path, methods, dependant in iter_route_contexts(app):
        for m in sorted(methods - {"HEAD", "OPTIONS"}):
            b = Binding(m, path)
            _walk(dependant, b)
            out.append(b)
    return out


def validate(registry: Registry, bindings: list[Binding]) -> list[str]:
    problems: list[str] = []
    bound: set[str] = set(ENGINE_BOUND_ACTIONS)
    for b in bindings:
        named = b.actions | b.declared
        bound |= named
        if not b.has_principal and not b.public and not b.path.startswith(PUBLIC_PREFIXES):
            problems.append(f"{b.method} {b.path}: no authenticated principal and not a public probe")
        elif not named and not b.authn_only and not b.public and not b.path.startswith(PUBLIC_PREFIXES):
            problems.append(f"{b.method} {b.path}: UNCLASSIFIED (use require_action / declares_actions / authenticated_only)")
        for a in sorted(named):
            act = registry.actions.get(a)
            if act is None:
                problems.append(f"{b.method} {b.path}: action '{a}' is not in the registry")
            elif act.status != "active":
                problems.append(f"{b.method} {b.path}: action '{a}' is {act.status}, not active")
    for act in registry.actions.values():
        if act.status == "active" and act.id not in bound:
            problems.append(
                f"action '{act.id}' is active but no route or invariant uses it (bind it or mark it reserved with a reason)"
            )
        for p in act.permissions:
            info = registry.permissions.get(p)
            if info is None:
                problems.append(f"action '{act.id}' requires unknown permission '{p}'")
            elif info.status == "retired":
                problems.append(f"action '{act.id}' requires retired permission '{p}'")
    enforced: set[str] = set()
    for act in registry.actions.values():
        if act.status == "active" and act.id in bound:
            enforced |= act.permissions
    for p in registry.permissions.values():
        if p.kind == "standard" and p.status == "active" and p.code not in enforced:
            problems.append(
                f"permission '{p.code}' is active but no bound action requires it (enforce it or mark it reserved with a reason)"
            )
        if p.status != "active" and not p.status_reason:
            problems.append(f"permission '{p.code}' is {p.status} without a reason")
    return problems
