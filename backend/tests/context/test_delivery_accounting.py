"""Retrieval accounting, shared budgets, duplicate and versioned outputs, completeness and grant gating of task-aware delivery."""

import dataclasses

from nexus.maf.context import planner, requirements
from nexus.maf.context.handoff import content_hash
from nexus.maf.prompt_metrics import estimated_tokens
from tests.context.support import FINANCE, MemoryStore, compactor, config, consumer, dependency, filler, report
from tests.context.test_handoff_and_compaction import REPORT, deliver

TIERS = report(
    ("Plans", "\n".join(f"SKU-{n} fee: ${n}0 per seat" for n in range(1, 31))),
    ("Other", "x"),
    ("Third", "y"),
    ("Fourth", "z"),
)


def _resolve(content, task, *, kept=(), budget=10_000):
    doc = planner.Doc("v1", content)
    doc.kept = list(kept)
    return doc, planner.resolve([doc], requirements.extract(task), retrieve=True, budget_tokens=budget)


def test_every_fetched_range_is_one_retrieval_call_and_counted_once():
    doc, state = _resolve(TIERS, "List the fee per seat")
    assert state.retrieval_calls == len(doc.fetched) == 30  # not capped by the length of the evidence lists
    assert state.retrieved_tokens == sum(estimated_tokens(b - a) for a, b in doc.fetched)
    _, again = _resolve(TIERS, "List the fee per seat and the seat fee")
    assert again.retrieval_calls == 30 and again.retrieved_tokens == state.retrieved_tokens  # the same range is not fetched again


def test_only_what_is_not_already_delivered_is_counted_as_retrieved():
    at = TIERS.index("SKU-5 fee")
    end = TIERS.index("\n", at)
    _, fresh = _resolve(TIERS, "SKU-5")
    _, part = _resolve(TIERS, "SKU-5", kept=[(at, at + 3)])
    assert fresh.retrieval_calls == part.retrieval_calls == 1 and part.retrieved_tokens <= fresh.retrieved_tokens
    _, held = _resolve(TIERS, "SKU-5", kept=[(at, end)])
    assert held.retrieved_tokens == 0 and held.retrieval_calls == 0 and not held.unsatisfied


def test_retrieved_evidence_is_traceable_to_the_original_and_the_budget_holds():
    _, state = _resolve(TIERS, "List the fee per seat", budget=10)
    assert state.retrieved_tokens <= 10 and state.unsatisfied
    assert all(q["status"] != "sufficient" for q in state.requirements)  # never marked satisfied
    _, state = _resolve(TIERS, "SKU-7")
    (evidence,) = [e for q in state.requirements for e in q["retrieved_evidence"]]
    assert evidence["content_hash"] == content_hash(TIERS) and evidence["output_version_id"] == "v1"
    a, b = evidence["range"]
    assert "SKU-7 fee" in TIERS[a:b]


def test_a_related_word_alone_never_satisfies_a_requirement():
    (churn,) = requirements.extract("State the churn rate.")
    for text in ("Churn is discussed in the appendix.", "Churn rate: unknown", "The churn rate: TBD"):
        assert requirements.status(churn, True, False, text) == "partially_sufficient"
    assert requirements.status(churn, True, False, "Churn rate: 7.5%") == "sufficient"
    assert requirements.status(churn, False, False, "") == "unverified"


def test_instruction_verbs_are_not_information_the_original_must_contain():
    (found,) = requirements.extract("Summarise launch plans.")
    assert "summaris" not in found.words and "launch" in found.words
    assert requirements.matches(found, "Launch")  # the heading alone names it


async def test_a_task_naming_a_section_gets_that_section_selectively():
    content = report(
        ("Overview", "Market study."),
        ("Launch", "Pilot ships on 2027-03-15.\nOwner: ticket OPS-117."),
        ("Background", filler("background", 20)),
        ("More", filler("more", 20)),
    )
    d = await deliver(content, "Summarise launch plans.")
    assert d.report["strategy"].startswith("handoff") and "2027-03-15" in d.content and "background narrative" not in d.content


async def test_a_figure_keeps_its_label_when_the_two_are_on_adjacent_lines():
    content = report(
        ("Overview", "Market study."),
        ("Costs", "Unit cost\n$42 per seat"),
        ("Background", filler("background", 20)),
        ("More", filler("more", 20)),
    )
    d = await deliver(content, "What is the unit cost per seat?")
    assert "Unit cost" in d.content and "$42 per seat" in d.content and "background narrative" not in d.content


async def test_dates_and_identifiers_named_by_the_task_are_never_left_out():
    d = await deliver(REPORT, "Who handles ACME-42, and what changed on 2026-03-01?")
    assert "ACME-42" in d.content and "2026-03-01" in d.content
    assert all(r["status"] != "unverified" for r in d.report["requirements"] if r["requirement"] in ("ACME-42", "2026-03-01"))


async def test_the_retrieval_budget_is_shared_by_every_dependency_of_a_step():
    task = "Calculate year-over-year revenue growth."
    omit = ("Previous-year revenue: ₹40 lakh",)  # left out of the stored handoff: only retrieval can supply it
    other = FINANCE.replace("Annual picture", "Yearly picture")

    async def run(**changes):
        store = MemoryStore(omit=omit)
        deps = [await dependency(store, FINANCE, key="first"), await dependency(store, other, key="second")]
        return await compactor(store, settings=config(**changes)).compact("step", ["b"], task, deps)

    ample = await run()
    fetch = ample[0].report["retrieved_tokens"]
    assert fetch > 0 and ample[1].report["retrieved_tokens"] == fetch and ample[1].report["fallback_reason"] is None
    one_only = dict(retrieval_budget_tokens=fetch + fetch // 2)  # room for one fetch, not for both
    first, second = await run(full_output_fallback=False, **one_only)
    assert first.report["retrieved_tokens"] == fetch and second.report["retrieved_tokens"] == 0
    assert second.report["incomplete"] is True and "INCOMPLETE" in second.content
    first, second = await run(**one_only)  # with the fallback on, the dependency that cannot be completed is sent whole
    assert second.content == other and second.report["fallback_reason"] == "requirement_not_satisfied"
    assert first.report["retrieved_tokens"] == fetch and second.report["retrieved_tokens"] == 0


async def test_a_duplicate_upstream_value_is_not_delivered_or_fetched_twice():
    store = MemoryStore()
    one = await dependency(store, REPORT, key="first")
    twin = dataclasses.replace(await dependency(store, REPORT, key="second"), duplicate_of="first")
    first, second = await compactor(store).compact("step", ["b"], "Compare pricing.", [one, twin])
    assert first.report["strategy"].startswith("handoff") and second.report["fallback_reason"] == "duplicate_input"
    assert second.content == '(same output as "first" above; not repeated)'


async def test_each_original_version_is_selected_from_and_none_is_changed():
    store = MemoryStore()
    old = await dependency(store, REPORT, key="findings")
    revised = REPORT.replace("$10 per seat", "$12 per seat")
    new = await dependency(store, revised, key="findings")  # the same source writing again: version 2
    assert sorted(r.version for r in store.rows.values()) == [1, 2]
    a, b = await compactor(store).compact("step", ["b"], "Compare pricing.", [old, new])
    assert "$10 per seat" in a.content and "$12 per seat" in b.content
    assert store.rows[old.outputs[0]["output_version_id"]].content == REPORT  # the first version is untouched
    assert a.report["output_hashes"] == [content_hash(REPORT)] and b.report["output_hashes"] == [content_hash(revised)]
    assert a.report["source_output_version_ids"] != b.report["source_output_version_ids"]


async def test_unavailable_dependencies_do_not_stop_the_others_being_selected():
    store = MemoryStore()
    gone = dataclasses.replace(await dependency(store, "x", key="gone"), outputs=(), sources=(), unavailable=True)
    present = await dependency(store, REPORT)
    missing, answered = await compactor(store).compact("step", ["b"], "Compare pricing.", [gone, present])
    assert missing.report["fallback_reason"] == "unavailable" and answered.report["strategy"].startswith("handoff")


async def test_a_grant_exists_only_for_a_model_known_to_use_it_and_only_when_something_was_left_out():
    for who in (consumer(tools=True), consumer(tools=None), consumer(tools=False), consumer(tools=True, calls=0)):
        d = await deliver(REPORT, "Compare pricing.", who=who)
        assert d.report["omitted_sections"]
        assert (d.retrieval is not None) is (who.tools is True and who.retrieval_calls > 0), who
        assert d.report["strategy"] == ("handoff_lazy" if d.retrieval else "handoff_excerpt")
    whole = await deliver(REPORT, "Proofread the entire document.")
    assert whole.retrieval is None and whole.content == REPORT


async def test_full_delivery_mode_and_disabled_compaction_deliver_everything():
    for settings in (config(delivery_mode="full"), config(compaction_enabled=False)):
        d = await deliver(REPORT, "Compare pricing.", settings=settings)
        assert d.content == REPORT and d.retrieval is None
