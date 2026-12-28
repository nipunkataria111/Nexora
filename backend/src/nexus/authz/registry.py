"""The action registry: WHAT each action needs, read from the database (authz_actions / authz_action_requirements / permissions).

Nothing here knows a role name or a permission code. An action is satisfied when the caller holds every `all` permission, at least
one `any` permission (when there are any), and, for a resource the caller does not own, every `foreign_resource` permission.
The registry is cached in-process and revalidated against the database's policy epoch (a sequence bumped by triggers on any change to
permissions, actions, requirements or role links, even by direct SQL), so a registry change is seen on the next request.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


class UnknownActionError(RuntimeError):
    """A route or service named an action that is not in the registry: a programming/deployment error, never a user error."""


@dataclass(frozen=True)
class Action:
    id: str
    scope: str  # 'platform' | 'project'
    resource_type: str | None
    status: str  # 'active' | 'reserved'
    description: str = ""
    all_of: frozenset[str] = field(default_factory=frozenset)
    any_of: frozenset[str] = field(default_factory=frozenset)
    foreign: frozenset[str] = field(default_factory=frozenset)

    def missing(self, held: Collection[str], *, owned: bool = True) -> list[str]:
        """Permission codes the caller lacks (empty = allowed). `owned=False` means the resource belongs to someone else."""
        held = held if isinstance(held, (set, frozenset)) else frozenset(held)
        out = sorted(self.all_of - held)
        if self.any_of and not (self.any_of & held):
            out.append(sorted(self.any_of)[0])
        if not owned:
            out += sorted(self.foreign - held)
        return out

    def satisfied(self, held: Collection[str], *, owned: bool = True) -> bool:
        return not self.missing(held, owned=owned)

    @property
    def permissions(self) -> frozenset[str]:
        return self.all_of | self.any_of | self.foreign


@dataclass(frozen=True)
class PermissionInfo:
    code: str
    scope: str
    category: str
    status: str
    kind: str
    status_reason: str | None = None


@dataclass(frozen=True)
class Registry:
    epoch: int
    actions: Mapping[str, Action]
    permissions: Mapping[str, PermissionInfo]

    def action(self, action_id: str) -> Action:
        try:
            return self.actions[action_id]
        except KeyError:
            raise UnknownActionError(f"action '{action_id}' is not registered (authz_actions)") from None

    def codes_of_kind(self, kind: str) -> frozenset[str]:
        return frozenset(p.code for p in self.permissions.values() if p.kind == kind)

    @property
    def platform_exception_codes(self) -> frozenset[str]:
        """The permission(s) that make a holder act in every live project: the ONE explicit platform exception."""
        return self.codes_of_kind("platform_exception")

    @property
    def grant_bypass_codes(self) -> frozenset[str]:
        """The permission(s) that lift the 'you can only hand out what you hold' rule."""
        return self.codes_of_kind("grant_bypass")

    def is_privileged(self, system_permissions: Collection[str]) -> bool:
        return bool(self.grant_bypass_codes & frozenset(system_permissions))

    def is_platform_admin(self, system_permissions: Collection[str]) -> bool:
        return bool(self.platform_exception_codes & frozenset(system_permissions))


_EPOCH = text("select last_value from authz_policy_epoch")
_PERMS = text("select code, scope, category, status, kind, status_reason from permissions")
_ACTIONS = text("select id, scope, resource_type, status, description from authz_actions")
_REQS = text("select action_id, permission_code, mode from authz_action_requirements")

_CACHE: dict[str, Registry] = {}


async def current_epoch(conn: AsyncConnection) -> int:
    return int((await conn.execute(_EPOCH)).scalar_one())


async def load(conn: AsyncConnection) -> Registry:
    epoch = await current_epoch(conn)
    perms = {r[0]: PermissionInfo(r[0], r[1], r[2], r[3], r[4], r[5]) for r in (await conn.execute(_PERMS)).all()}
    reqs: dict[str, dict[str, set[str]]] = {}
    for action_id, code, mode in (await conn.execute(_REQS)).all():
        reqs.setdefault(action_id, {"all": set(), "any": set(), "foreign_resource": set()})[mode].add(code)
    actions: dict[str, Action] = {}
    for r in (await conn.execute(_ACTIONS)).all():
        q = reqs.get(r[0], {"all": set(), "any": set(), "foreign_resource": set()})
        actions[r[0]] = Action(
            r[0], r[1], r[2], r[3], r[4] or "", frozenset(q["all"]), frozenset(q["any"]), frozenset(q["foreign_resource"])
        )
    return Registry(epoch, actions, perms)


async def get_registry(conn: AsyncConnection) -> Registry:
    """The current registry; reloaded only when the database's policy epoch moved (one tiny read per call)."""
    key = conn.engine.url.render_as_string(hide_password=True)
    epoch = await current_epoch(conn)
    cached = _CACHE.get(key)
    if cached is not None and cached.epoch == epoch:
        return cached
    fresh = await load(conn)
    _CACHE[key] = fresh
    return fresh


def forget_cache() -> None:
    _CACHE.clear()
