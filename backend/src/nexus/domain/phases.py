"""Project phase rules (pure): order and dependencies.

A plan is the project's phases in order. A phase is only a place to organise a project's work: it has a name, roles, workflows and
an optional list of earlier phases it follows. It has no state and never decides whether a workflow may run.

One rule holds at all times: a phase depends only on phases BEFORE it in the order, so a circular dependency cannot be expressed.

Every change (order, dependencies, add, delete) is judged by building the plan it would produce and checking the rule, so there is
no second, separate list of "what may be edited when".
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace

from nexus.core.errors import ValidationFailedError


@dataclass(frozen=True)
class Phase:
    id: str
    name: str
    follows_previous: bool = True
    depends_on: frozenset[str] = frozenset()


Plan = Sequence[Phase]


def resolve(plan: Plan) -> list[Phase]:
    """The plan with every dependency set for its order: a phase that follows the previous one depends on exactly that one;
    a phase with its own list keeps it, and every entry must be earlier in the order."""
    out: list[Phase] = []
    earlier: set[str] = set()
    names = {p.id: p.name for p in plan}
    for p in plan:
        if p.follows_previous:
            p = replace(p, depends_on=frozenset({out[-1].id}) if out else frozenset())
        else:
            unknown = p.depends_on - names.keys()
            if unknown:
                raise ValidationFailedError("a phase can only depend on phases of the same project (phase.unknown_dependency)")
            later = sorted(names[d] for d in p.depends_on - earlier)
            if later:
                raise ValidationFailedError(
                    f"'{p.name}' can only depend on phases before it, which also prevents circular dependencies; "
                    f"not before it: {', '.join(later)} (phase.dependency_order)"
                )
        earlier.add(p.id)
        out.append(p)
    return out


def checked(plan: Plan) -> list[Phase]:
    return resolve(plan)


def without(plan: Plan, phase_id: str) -> list[Phase]:
    """The plan after deleting a phase: whoever listed it now follows what IT followed."""
    victim = next(p for p in plan if p.id == phase_id)
    rest = [
        replace(p, depends_on=(p.depends_on - {phase_id}) | victim.depends_on)
        if not p.follows_previous and phase_id in p.depends_on
        else p
        for p in plan
        if p.id != phase_id
    ]
    return checked(rest)
