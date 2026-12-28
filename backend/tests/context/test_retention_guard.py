"""Narrow requirements, the excerpt-size guard, and content-based "nothing omitted" accounting."""

import json

import pytest

from nexus.domain.context_settings import parse_overrides
from nexus.maf.context import planner, requirements, selection
from nexus.maf.context.delivery import Plan, render
from nexus.maf.context.engine import Dependency
from nexus.maf.context.handoff import content_hash
from nexus.maf.context.model_assist import Record
from nexus.maf.prompt_metrics import estimated_tokens
from tests.context.support import FINANCE, MemoryStore, compactor, config, consumer, dependency, filler, report
from tests.context.test_handoff_and_compaction import REPORT, deliver

TOPICS = ["alpha", "bravo", "candy", "delta", "eagle", "fable", "gamma", "hotel", "india", "jolly"]
# ten equal-sized sections: keeping the intro and k-1 named topics retains exactly k/10 of the original
EQUAL = report(("Intro", "Plain intro notes follow."), *((t.title(), f"Plain {t} notes follow.") for t in TOPICS[1:]))
ROLE = (  # a role description: it can name every topic of a document, none of them is this step's task
    "You are the writer of a long product definition. Cover " + ", ".join(TOPICS) + " and every other section of the document."
)


def _pick(count: int) -> str:
    return "Compare " + ", ".join(TOPICS[1:count]) + "."  # count-1 topics (+ the always-kept opening) of ten sections


# --- Task 1: what generates requirements ---------------------------------------------------------------------------------


def test_a_long_role_description_adds_no_topic_requirements():
    asked, used = requirements.extract_task("Compare alpha.", [ROLE])
    assert [r.text for r in asked] == ["Compare alpha"] and used is False
    assert len(requirements.extract(ROLE)) > 8  # what the whole block used to contribute


def test_broad_instructions_never_add_requirements_but_specific_ones_help_identify_the_task():
    from nexus.maf.context import task_inference

    broad = task_inference.infer("Compare alpha.", ROLE + " Always cite ticket OPS-117 and 2027-01-15.")
    assert broad.objective == "Compare alpha." and "instructions_broad_ignored" in broad.signals
    narrow = task_inference.infer("Compare alpha.", "Report on staffing.")
    assert "staffing" in narrow.objective and "Compare alpha" in narrow.objective


def test_a_request_with_nothing_to_check_has_an_unknown_scope_and_a_broad_role_does_not_replace_it():
    from nexus.maf.context import task_inference

    scope = requirements.task_scope("")
    assert scope.requirements == () and scope.determined is False
    assert task_inference.infer("", ROLE).confidence == "low"


def test_requirement_kinds_describe_information_not_roles():
    kinds = {
        r.text: requirements.kind_of(r)
        for r in requirements.extract("Report the 2027-01-15 deadline, ticket OPS-117, the budget and the market.")
    }
    assert set(kinds.values()) >= {"date", "exact", "conceptual"}


async def test_generic_instructions_do_not_widen_a_short_request():
    d = await deliver(EQUAL, "Compare bravo.", who=consumer(instructions=ROLE))
    assert d.report["strategy"].startswith("handoff") and "bravo notes" in d.content
    assert all(f"{t} notes" not in d.content for t in TOPICS if t != "bravo")
    assert len(d.report["requirements"]) == 1


async def test_a_document_with_many_sections_and_two_relevant_ones():
    d = await deliver(EQUAL, "Compare bravo and candy.", who=consumer(instructions=ROLE))
    kept = [t for t in TOPICS if f"{t} notes" in d.content]
    assert kept == ["bravo", "candy"] and d.report["retention_ratio"] == pytest.approx(0.3)
    assert "intro notes" in d.content and d.report["fallback_reason"] is None


async def test_a_task_that_asks_for_decisions_and_constraints_keeps_every_one_of_them():
    content = report(
        ("Overview", "Product study."),
        ("Scope", "We decided to ship the web app first.\n" + filler("scope", 6)),
        ("Limits", "The budget must not exceed 40 lakh.\n" + filler("limits", 6)),
        ("Story", filler("story", 14)),
        ("Culture", filler("culture", 14)),
        ("Weather", filler("weather", 14)),
    )
    d = await deliver(content, "List the decisions and constraints.", who=consumer(instructions=ROLE))
    assert "decided to ship the web app first" in d.content and "must not exceed 40 lakh" in d.content
    assert "story narrative" not in d.content and d.report["strategy"].startswith("handoff")


# --- Task 2: the size guard ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "topics, expected, delivered",
    [(2, 0.3, True), (5, 0.6, True), (6, 0.7, True), (7, 0.8, False), (9, 1.0, False)],
    ids=["30%", "60%", "70%-exactly-the-threshold", "80%", "100%"],
)
async def test_the_retention_threshold_boundaries(topics, expected, delivered):
    d = await deliver(
        EQUAL, _pick(topics + 1), who=consumer(instructions=ROLE), settings=config(compaction_max_retention_ratio=0.70)
    )
    if delivered:
        assert d.report["strategy"].startswith("handoff") and d.report["fallback_reason"] is None
        assert d.report["retention_ratio"] == pytest.approx(expected) and d.content != EQUAL
    else:
        assert d.content == EQUAL and d.report["strategy"] == "full"
        assert d.report["fallback_reason"] == ("nothing_omitted" if expected == 1.0 else "excerpt_too_large")
        assert d.report["delivery_mode"] == "full"
        if expected < 1.0:
            assert d.report["proposed_retention_ratio"] == pytest.approx(expected)


async def test_the_threshold_is_a_setting_not_code():
    task, who = _pick(8), consumer(instructions=ROLE)  # seven of ten sections retained
    tight = await deliver(EQUAL, task, who=who, settings=config(compaction_max_retention_ratio=0.5))
    loose = await deliver(EQUAL, task, who=who, settings=config(compaction_max_retention_ratio=0.9))
    assert tight.report["fallback_reason"] == "excerpt_too_large" and loose.report["strategy"].startswith("handoff")
    assert parse_overrides('{"projects": {"p": {"compaction_max_retention_ratio": 0.5}}}')["projects"]["p"] == {
        "compaction_max_retention_ratio": 0.5
    }
    with pytest.raises(ValueError):
        parse_overrides('{"projects": {"p": {"compaction_max_retention_ratio": "high"}}}')


async def test_the_fallback_sends_the_original_exactly_with_nothing_retrieved_or_granted():
    d = await deliver(EQUAL, _pick(8), who=consumer(instructions=ROLE), settings=config(compaction_max_retention_ratio=0.5))
    assert d.content == EQUAL and content_hash(d.content) == d.report["output_hashes"][0]
    assert d.retrieval is None and d.report["omitted_sections"] == [] and d.report["requirements"] == []
    assert d.report["retained_original_tokens"] == d.report["original_tokens"] and d.report["excerpt_overhead_tokens"] == 0


async def test_a_value_that_cannot_be_sent_whole_stays_an_excerpt_whatever_it_retains():
    tiny = consumer(instructions=ROLE, context=1700)  # leaves room for the excerpt, not for the whole original
    big = report(*((t.title(), "\n".join(f"Plain {t} notes line {n} follows here." for n in range(60))) for t in TOPICS))
    d = await deliver(big, _pick(8), who=tiny, settings=config(compaction_max_retention_ratio=0.1))
    assert d.report["strategy"].startswith("handoff") and d.report["fallback_reason"] is None


# --- Task 3: what was really omitted -------------------------------------------------------------------------------------


def _render(content, keep, *, tool=False):
    doc = planner.Doc("v1", content)
    d = Dependency("findings", content, ({"output_version_id": "v1", "content_hash": content_hash(content)},))
    record = Record("findings", ["v1"], "s", ["b"], len(content), estimated_tokens(len(content)))
    text, _, _ = render(d, [doc], Plan({"v1": keep(doc)}, tool, False), record)
    return doc, text, record


def test_everything_delivered_plus_metadata_is_not_an_omission():
    doc, text, record = _render(EQUAL, lambda d: [(0, len(d.content))])
    assert record.meaningful_omitted_chars == 0 and record.retention_ratio == 1.0
    assert record.omitted_sections == [] and text.startswith("(Excerpt for your task")
    assert record.excerpt_overhead_tokens > 0  # the header is generated text, never counted as original
    whole = estimated_tokens(len(EQUAL))
    assert 0.9 * whole <= record.retained_original_tokens <= whole  # the blank lines between parts are not retained


def test_formatting_only_differences_are_not_an_omission():
    stripped = lambda d: [(u.start, u.start + len(d.content[u.start : u.end].rstrip())) for u in d.analysis.units]  # noqa: E731
    _, _, record = _render(EQUAL, stripped)
    assert record.meaningful_omitted_chars == 0 and record.retention_ratio == 1.0
    assert selection.meaningful_chars("a b\n\n c", [(0, 7)]) == 3


def test_a_json_document_with_every_member_kept_omits_nothing():
    value = json.dumps({f"k{n}": f"value {n} " * 80 for n in range(6)})
    _, _, record = _render(value, lambda d: [(0, len(d.content))])
    assert record.meaningful_omitted_chars == 0
    _, _, partial = _render(value, lambda d: [(d.analysis.units[0].start, d.analysis.units[0].end)])
    assert partial.meaningful_omitted_chars > 0 and 0 < partial.retention_ratio < 1


def test_a_part_that_is_cut_is_a_meaningful_omission():
    _, text, record = _render(EQUAL, lambda d: [(d.analysis.units[0].start, d.analysis.units[0].end)])
    assert record.meaningful_omitted_chars > 0 and record.retention_ratio == pytest.approx(0.1)
    assert "[omitted:" in text and record.omitted_sections


async def test_token_accounting_separates_original_overhead_retrieved_and_savings():
    d = await deliver(EQUAL, "Compare bravo and candy.", who=consumer(instructions=ROLE))
    r = d.report
    assert r["retained_original_tokens"] < r["original_tokens"] and r["excerpt_overhead_tokens"] > 0
    assert abs(r["retained_original_tokens"] + r["excerpt_overhead_tokens"] - r["final_tokens"]) <= 1
    assert r["net_savings_tokens"] == r["original_tokens"] - r["final_tokens"] - r["expected_overhead_tokens"]
    for field in ("retrieved_tokens", "delivery_mode", "fallback_reason", "retention_ratio"):
        assert field in r


# --- retrieval and completeness are unchanged ----------------------------------------------------------------------------

LEFT_OUT = ("Previous-year revenue: ₹40 lakh",)  # not in the stored handoff: only retrieval can supply it
GROWTH = "Calculate year-over-year revenue growth."


async def test_missing_required_content_is_fetched_by_the_backend_and_counted_separately():
    store = MemoryStore(omit=LEFT_OUT)
    comp = compactor(store, consumer(tools=False, calls=0), settings=config(compaction_max_retention_ratio=1.0))
    (d,) = await comp.compact("step", ["b"], GROWTH, [await dependency(store, FINANCE)])
    r = d.report
    assert "Previous-year revenue: ₹40 lakh" in d.content and r["strategy"] == "handoff_excerpt"
    assert r["retrieved_tokens"] > 0 and r["retrieval_calls"] > 0 and d.retrieval is None  # no model tool was involved
    assert r["retained_original_tokens"] >= r["retrieved_tokens"]  # fetched text is original content that is retained


async def test_missing_required_content_without_any_retrieval_sends_the_original_exactly():
    store = MemoryStore(omit=LEFT_OUT)
    comp = compactor(store, consumer(tools=False, calls=0), settings=config(backend_retrieval_enabled=False))
    (d,) = await comp.compact("step", ["b"], GROWTH, [await dependency(store, FINANCE)])
    assert d.content == FINANCE and d.report["fallback_reason"] == "requirement_not_satisfied"
    assert d.report["delivery_mode"] == "full" and d.retrieval is None


async def test_a_tool_capable_model_still_gets_a_grant_for_a_genuine_excerpt():
    d = await deliver(
        EQUAL, "Compare bravo and candy.", who=consumer(instructions=ROLE), settings=config(backend_retrieval_enabled=False)
    )
    assert d.report["strategy"] == "handoff_lazy" and d.retrieval is not None
    assert d.retrieval["source"]["complete"] is False and 'source_output_id "findings"' in d.content


async def test_the_guard_does_not_touch_whole_source_tasks_or_full_mode():
    whole = await deliver(REPORT, "Proofread the entire document.")
    assert whole.content == REPORT and whole.report["fallback_reason"] == "task_needs_whole_output"
    full = await deliver(EQUAL, "Compare bravo.", settings=config(delivery_mode="full"))
    assert full.content == EQUAL and full.report["fallback_reason"] == "full_delivery_mode"


async def test_instructions_that_name_the_whole_document_do_not_force_full_delivery():
    role = ROLE + " Review and proofread the entire document."
    d = await deliver(EQUAL, "Compare bravo.", who=consumer(instructions=role))
    assert d.report["strategy"].startswith("handoff") and d.report["fallback_reason"] is None


async def test_an_explicit_whole_source_request_still_delivers_everything():
    d = await deliver(EQUAL, "Proofread the entire document.", who=consumer(instructions=ROLE))
    assert d.report["strategy"] == "full" and d.report["fallback_reason"] == "task_needs_whole_output"


async def test_an_empty_request_sends_the_whole_value_with_a_reason():
    d = await deliver(EQUAL, "", who=consumer(instructions=ROLE))
    assert d.report["strategy"] == "full" and d.report["fallback_reason"] == "task_scope_unknown"
