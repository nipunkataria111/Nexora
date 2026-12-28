"""Automatic task inference wired into delivery: precedence, confidence, per-agent handoffs, caching, shadow mode."""

import pytest

from nexus.maf.context import compact_handoff, handoff_validation
from nexus.maf.context import task_inference as ti
from nexus.maf.context.compaction import OutputCompactor
from nexus.maf.context.model_assist import Record
from tests.context.support import MemoryStore, compactor, config, consumer, dependency, report
from tests.context.test_handoff_and_compaction import deliver
from tests.context.test_retention_guard import EQUAL, ROLE, TOPICS

# --- inference -----------------------------------------------------------------------------------------------------------


def test_override_wins_and_is_high_confidence():
    t = ti.infer("Compare alpha.", "Report on staffing.", override="Summarise bravo.")
    assert (
        t.inference_method == "override" and t.confidence == "high" and "bravo" in t.objective and "staffing" not in t.objective
    )


def test_role_sentences_are_set_aside_and_specific_instructions_join_the_request():
    t = ti.infer("Evaluate the cafe.", "You are an experienced business analyst. Assess financial feasibility.")
    assert "feasibility" in t.objective and "experienced" not in t.objective and "Evaluate the cafe" in t.objective


def test_agreement_between_sources_is_high_and_divergence_is_medium():
    agree = ti.infer("Review the staffing plan.", "Report on staffing risks.", agent_name="Staffing reviewer")
    diverge = ti.infer("Review the staffing plan.", "Describe the premises.")
    assert agree.confidence == "high" and "instructions_and_request_agree" in agree.signals
    assert diverge.confidence == "medium" and "instructions_and_request_diverge" in diverge.signals


def test_a_broad_instruction_is_ignored_and_the_request_decides():
    t = ti.infer("Compare bravo.", ROLE)
    assert t.objective == "Compare bravo." and t.confidence == "high" and "instructions_broad_ignored" in t.signals


def test_nothing_specific_is_low_confidence():
    for request, instructions in [("", ""), ("", ROLE), ("Do it.", "You are helpful.")]:
        assert ti.infer(request, instructions).confidence == "low"


def test_broad_request_is_medium_and_task_context_is_structured():
    t = ti.infer("Write a plan. You must not exceed the budget.", dependency_keys=["findings"])
    assert t.source_dependencies == ("findings",) and any("must not" in c for c in t.constraints)
    assert t.expected_output and t.required_information


def test_fingerprints_differ_for_different_tasks_and_are_stable():
    a, b = ti.infer("Compare bravo."), ti.infer("Compare candy.")
    assert a.fingerprint == ti.infer("Compare bravo.").fingerprint != b.fingerprint


# --- delivery ------------------------------------------------------------------------------------------------------------


async def test_two_agents_with_different_instructions_receive_different_handoffs_from_one_output():
    store = MemoryStore()
    a, b = consumer("a", "Report on bravo."), consumer("b", "Describe candy.")
    comp = compactor(store, a, b)
    dep = await dependency(store, EQUAL)
    (da,) = await comp.compact("s", ["a"], "Prepare the notes.", [dep])
    (db,) = await comp.compact("s", ["b"], "Prepare the notes.", [dep])
    assert "bravo notes" in da.content and "candy notes" not in da.content
    assert "candy notes" in db.content and "bravo notes" not in db.content
    assert da.report["task_fingerprint"] != db.report["task_fingerprint"] and da.report["task_inference_tokens"] > 0


async def test_ambiguous_task_sends_the_whole_original_with_the_reason():
    d = await deliver(EQUAL, "Do it.", who=consumer(instructions="You are helpful."))
    assert d.report["strategy"] == "full" and d.report["fallback_reason"] == "task_scope_unknown"
    assert d.report["task_confidence"] == "low"  # recorded, with the reason above


async def test_medium_confidence_without_a_recovery_path_sends_everything():
    lone = consumer("b", "Describe the premises.", tools=False, calls=0)
    settings = config(backend_retrieval_enabled=False, relevance_guard="lexical")
    d = await deliver(EQUAL, "Compare bravo.", who=lone, settings=settings)  # instructions and request diverge: medium
    assert d.report["strategy"] == "full" and d.report["fallback_reason"] in (
        "task_confidence_medium_not_recoverable",
        "no_retrieval_path",
    )


async def test_task_override_from_settings_decides_the_task():
    d = await deliver(EQUAL, "Prepare the notes.", settings=config(task_override="Compare candy."))
    assert "candy notes" in d.content and "bravo notes" not in d.content


async def test_task_inference_off_uses_the_request_only():
    who = consumer("b", "Report on bravo.")
    on = await deliver(EQUAL, "Compare candy.", who=who)
    off = await deliver(EQUAL, "Compare candy.", who=who, settings=config(task_inference=False))
    assert "bravo notes" in on.content and "bravo notes" not in off.content


async def test_same_task_reuses_the_cached_plan_and_a_different_task_does_not():
    store = MemoryStore()
    who = consumer("b", "Report on bravo.")
    comp = compactor(store, who)
    dep = await dependency(store, EQUAL)
    first = (await comp.compact("s", ["b"], "Compare candy.", [dep]))[0]
    again = (await comp.compact("s", ["b"], "Compare candy.", [dep]))[0]
    other = (await comp.compact("s", ["b"], "Compare delta.", [dep]))[0]
    assert (first.report["cache"], again.report["cache"], other.report["cache"]) == ("miss", "hit", "miss")
    assert again.content == first.content != other.content


async def test_changed_instructions_do_not_reuse_a_plan():
    store = MemoryStore()
    dep = await dependency(store, EQUAL)
    one = compactor(store, consumer("b", "Report on bravo."))
    two = compactor(store, consumer("b", "Report on delta."))
    await one.compact("s", ["b"], "Compare candy.", [dep])
    assert (await two.compact("s", ["b"], "Compare candy.", [dep]))[0].report["cache"] == "miss"


async def test_shadow_mode_delivers_the_originals_and_records_what_would_have_been_sent():
    store = MemoryStore()
    comp = compactor(store, consumer(), settings=config(delivery_mode="shadow"))
    dep = await dependency(store, EQUAL)
    (d,) = await comp.compact("s", ["b"], "Compare bravo.", [dep])
    assert d.content == EQUAL and d.sent is None and d.retrieval is None
    assert d.report["delivery_mode"] == "shadow" and d.report["fallback_reason"] == "shadow_mode"
    assert (
        d.report["shadow"]["strategy"].startswith("handoff") and d.report["shadow"]["final_tokens"] < d.report["original_tokens"]
    )
    assert d.report["shadow"]["estimated"] is True


async def test_full_mode_is_unchanged():
    d = await deliver(EQUAL, "Compare bravo.", settings=config(delivery_mode="full"))
    assert d.content == EQUAL and d.report["strategy"] == "full"


async def test_delivery_records_the_evidence_check_of_the_claims_it_rests_on():
    content = report(
        ("Intro", "Plain intro."),
        ("Limits", "The budget must not exceed 40 lakh."),
        *((t.title(), f"Plain {t} notes.") for t in TOPICS[1:]),
    )
    d = await deliver(content, "List the constraints.")
    assert d.report["handoff_check"] in (None, "valid", "repaired")
    assert d.report["handoff_check"] != "invalid"


# --- the validation gate -------------------------------------------------------------------------------------------------


async def test_an_invalid_claim_set_sends_the_whole_original(monkeypatch):
    real = handoff_validation.validate

    def broken(handoff, sources, wanted):
        result = real(handoff, sources, wanted)
        result.issues.append(handoff_validation.Issue("grounding", "forced", None))  # cannot be repaired by dropping a claim
        return result

    monkeypatch.setattr(handoff_validation, "validate", broken)
    content = report(
        ("Intro", "Plain intro."),
        ("Limits", "The budget must not exceed 40 lakh."),
        *((t.title(), f"Plain {t} notes.") for t in TOPICS[1:]),
    )
    d = await deliver(content, "List the constraints.")
    assert d.report["strategy"] == "full" and d.report["fallback_reason"] == "handoff_validation_failed"


def test_settings_accept_the_new_choices_and_reject_bad_ones():
    from nexus.domain.context_settings import parse_overrides

    ok = parse_overrides('{"steps": {"w/s": {"delivery_mode": "shadow", "task_override": "Do X.", "task_inference": false}}}')
    assert ok["steps"]["w/s"]["delivery_mode"] == "shadow"
    with pytest.raises(ValueError):
        parse_overrides('{"steps": {"w/s": {"task_override": 5}}}')
    with pytest.raises(ValueError):
        parse_overrides('{"steps": {"w/s": {"delivery_mode": "reckless"}}}')


def test_unused_imports_are_the_modules_under_test():
    assert compact_handoff.SCHEMA_VERSION and OutputCompactor and Record
