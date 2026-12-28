"""Pure authorization rules: user lifecycle state machine and the grant-subset rule."""

from collections.abc import Collection

from nexus.core.errors import ConflictError

# action -> (allowed source statuses, resulting status)
USER_TRANSITIONS: dict[str, tuple[frozenset[str], str]] = {
    "approve": (frozenset({"pending", "rejected"}), "approved"),  # a rejection can be reversed by approving (N-59)
    "reject": (frozenset({"pending"}), "rejected"),
    "disable": (frozenset({"approved"}), "disabled"),
    "enable": (frozenset({"disabled"}), "approved"),
}


class InvalidTransitionError(ConflictError):
    code = "user.invalid_transition"


class GrantSubsetError(Exception):
    """Raised with the missing permission codes when a caller tries to grant more than they hold."""

    def __init__(self, missing: Collection[str]) -> None:
        super().__init__("grant exceeds caller permissions")
        self.missing = sorted(missing)


def next_user_status(current: str, action: str) -> str:
    sources, result = USER_TRANSITIONS[action]
    if current not in sources:
        raise InvalidTransitionError(f"cannot {action} a user whose status is '{current}'")
    return result


def check_grant_subset(held: Collection[str], granted: Collection[str], *, privileged: bool) -> None:
    """A caller may create/edit/assign a role only if they hold every permission in it, unless they hold the separate
    `role:assign_privileged` permission. There is no wildcard and no administrator shortcut."""
    if privileged:
        return
    missing = set(granted) - set(held)
    if missing:
        raise GrantSubsetError(missing)
