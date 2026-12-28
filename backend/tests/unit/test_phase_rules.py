"""Phase order and dependency rules (pure). A phase has no state."""

import pytest

from nexus.core.errors import ValidationFailedError
from nexus.domain import phases as rules
from nexus.domain.phases import Phase


def plan(*specs):
    """("a",) follows the previous phase; ("c", {"a"}) has its own list."""
    out = [Phase(s[0], s[0].upper(), True) if len(s) == 1 else Phase(s[0], s[0].upper(), False, frozenset(s[1])) for s in specs]
    return rules.resolve(out)


def deps(p):
    return {x.id: set(x.depends_on) for x in p}


def test_phases_follow_the_previous_one_by_default_and_custom_lists_allow_branches():
    p = plan(("a",), ("b",), ("c", {"a"}), ("d", {"b", "c"}), ("e", set()))
    assert deps(p) == {"a": set(), "b": {"a"}, "c": {"a"}, "d": {"b", "c"}, "e": set()}


@pytest.mark.parametrize("own", [{"b"}, {"a"}, {"nope"}])
def test_a_phase_cannot_depend_on_itself_a_later_phase_or_a_stranger(own):
    # "a" comes first, so nothing is before it
    with pytest.raises(ValidationFailedError):
        plan(("a", own), ("b",))


def test_reordering_relinks_sequential_phases_and_refuses_to_break_a_custom_one():
    a, b, c = plan(("a",), ("b",), ("c",))
    assert deps(rules.resolve([c, a, b])) == {"c": set(), "a": {"c"}, "b": {"a"}}
    a, b, c = plan(("a",), ("b",), ("c", {"b"}))
    with pytest.raises(ValidationFailedError, match="before it"):
        rules.resolve([a, c, b])


def test_deleting_passes_the_waiting_list_on():
    a, b, c = plan(("a",), ("b",), ("c", {"b"}))
    assert deps(rules.without([a, b, c], "b")) == {"a": set(), "c": {"a"}}  # c now follows what b followed
    a, b, c = plan(("a",), ("b",), ("c",))
    assert deps(rules.without([a, b, c], "b")) == {"a": set(), "c": {"a"}}
