"""Structured handoff contract and task-aware delivery: formats, tasks, critical information, fallbacks."""

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from nexus.maf.context import contract, relevance, requirements
from nexus.maf.context.handoff import content_hash
from nexus.maf.context.reduction import reduce_text
from tests.context.support import FINANCE, MemoryStore, compactor, config, consumer, dependency, filler, report

REPORT = report(
    ("Overview", "Competitor study."),
    ("Pricing", "Acme price: $10 per seat as of 2026-03-01\nDiscount: 15% for annual plans"),
    ("Features", "Acme features offline mode and ticket id ACME-42."),
    ("Positioning", "Acme positioning is the budget choice."),
    ("Background", filler("background", 30)),
    ("Anecdotes", filler("anecdote", 30)),
    ("Caveats", "The survey must not be quoted publicly.\nRisk: regional data is unverified."),
)


async def deliver(content, task, *, settings=None, store=None, **kwargs):
    store = store or MemoryStore()
    who = kwargs.pop("who", consumer())
    comp = compactor(store, who, settings=settings, **kwargs)
    (d,) = await comp.compact("step", [who.agent_id], task, [await dependency(store, content)])
    return d


@pytest.mark.parametrize(
    "content",
    [
        "Plain text.\nThe total must stay under 500.\nSource: https://example.test/a",
        "## Findings\n- decided to keep SKU_9\n- risk: late delivery",
        json.dumps({"constraints": "must not exceed 40", "total": 38, "note": "approved"}),
        "```python\nLIMIT = 5\n```\n\nMust keep the limit.",
        "| item | cost |\n|---|---|\n| a | 10 |",
    ],
    ids=["text", "markdown", "json", "code", "table"],
)
def test_handoff_items_are_ranges_of_the_original_in_any_format(content):
    built = contract.build(content, source_step_id="s")
    assert contract.invalid_reason(built, content) is None
    assert built["content_hash"] == content_hash(content)
    items = [i for c in contract.CATEGORIES for i in built[c]]
    assert items and all(0 <= i["start"] < i["end"] <= len(content) for i in items)
    assert all(i["section"].startswith("s") for i in items)


def test_a_handoff_of_other_content_or_with_bad_ranges_is_not_trusted():
    built = contract.build(REPORT, source_step_id="s")
    assert contract.invalid_reason(built, REPORT + " changed") == "handoff_content_mismatch"
    assert contract.invalid_reason({**built, "facts": [{"start": 0, "end": 10**9}]}, REPORT) == "handoff_range_invalid"
    assert contract.invalid_reason({"handoff_version": 99}, REPORT) == "unknown_handoff_version"


async def test_different_tasks_get_different_excerpts_of_one_original():
    store = MemoryStore()
    analyst = await deliver(REPORT, "Compare competitor pricing.", store=store)
    writer = await deliver(REPORT, "Describe market positioning.", store=store)
    assert analyst.content != writer.content
    assert "positioning is the budget choice" in writer.content
    for kept in ("$10", "2026-03-01", "15%"):  # the analyst's values, with their date
        assert kept in analyst.content and kept not in writer.content, kept  # and not the writer's business
    for kept in ("must not be quoted",):  # a binding constraint governs whatever either of them does next
        assert kept in analyst.content and kept in writer.content, kept
    assert "ACME-42" not in analyst.content and "regional data" not in writer.content  # unrelated: omitted, retrievable
    assert "narrative continues" not in analyst.content
    assert analyst.report["strategy"] == "handoff_lazy" and analyst.report["net_savings_tokens"] > 0
    assert "[omitted:" in analyst.content


async def test_unseparable_small_outputs_and_whole_document_tasks_are_sent_unchanged():
    small = await deliver("Short answer: 12.", "Compare pricing.", settings=config(compaction_select_min_tokens=0))
    assert (
        small.content == "Short answer: 12." and small.report["fallback_reason"] == "not_separable"
    )  # size is no longer the reason
    whole = await deliver(REPORT, "Review the report and fix errors.")
    assert whole.content == REPORT and whole.report["fallback_reason"] == "task_needs_whole_output"


SHORT = report(
    ("Overview", "Competitor study."),
    ("Pricing", "Acme price: $10 per seat."),
    ("Features", "Acme features offline mode."),
    ("Positioning", "Acme is the budget choice."),
    ("Risks", "Risk: regional data is unverified."),
)


async def test_a_short_output_with_unrelated_sections_is_still_delivered_selectively():
    assert len(SHORT) // 4 < 100  # well under any size threshold
    d = await deliver(SHORT, "Compare pricing.", settings=config(compaction_select_min_tokens=0, compaction_min_tokens=1000))
    assert d.report["strategy"].startswith("handoff") and "$10 per seat" in d.content
    assert "offline mode" not in d.content and d.report["omitted_sections"] and d.report["fallback_reason"] is None


async def test_unverifiable_requirements_send_the_whole_output_but_small_savings_do_not():
    vague = await deliver(REPORT, "Ponder zebras.")
    assert vague.content == REPORT and vague.report["fallback_reason"] == "requirements_unverifiable"
    tiny = await deliver(REPORT, "Compare pricing.", settings=config(compaction_min_saving_tokens=100_000))
    assert tiny.content != REPORT and tiny.report["strategy"].startswith("handoff")  # savings are not a gate
    assert tiny.report["fallback_reason"] is None and tiny.report["handoff_validation"] == "passed"


async def test_retrieval_overhead_is_reported_but_never_a_reason_to_send_everything():
    d = await deliver(REPORT, "Compare pricing.", settings=config(retrieval_expected_ratio=0.99))
    assert d.content != REPORT and d.report["strategy"].startswith("handoff") and d.report["fallback_reason"] is None
    assert d.report["expected_overhead_tokens"] > 0  # measured and recorded


async def test_duplicate_blocks_are_removed_losslessly():
    paragraph = "Unique paragraph about the market. " * 8
    doubled = f"## A\n{paragraph}\n\n## A\n{paragraph}\n\n## B\nOther."
    d = await deliver(doubled, "Review it.")
    assert d.report["strategy"] == "lossless" and d.content == reduce_text(doubled) and d.content.count("## A") == 1


async def test_code_is_never_cut():
    code = "\n".join(f"def handler_{n}(x):\n    return x + {n};" for n in range(60))
    d = await deliver(code, "Explain handler_3 behaviour.")
    assert d.content == code and d.report["fallback_reason"] == "not_separable"


async def test_json_excerpt_stays_valid_json():
    value = json.dumps({"pricing": {"acme": 10}, **{f"story_{n}": filler("story", 6) for n in "abcdefgh"}})
    d = await deliver(value, "Compare pricing.")
    assert d.report["strategy"].startswith("handoff")
    assert json.loads(d.content.split("\n")[-1])["pricing"] == {"acme": 10}


async def test_multilingual_content_is_not_cut_by_english_cues():
    hindi = report(*((f"भाग {n}", f"यह भाग {n} की सामान्य पृष्ठभूमि है।\n" * 10) for n in range(6)))
    d = await deliver(hindi, "Compare pricing.")
    assert d.content == reduce_text(hindi) and d.report["fallback_reason"] == "unclassifiable_language"


async def test_unknown_or_unsupported_tool_support_never_gets_a_retrieval_grant():
    off = config(backend_retrieval_enabled=False)
    lazy = await deliver(REPORT, "Compare pricing.", settings=off)
    assert lazy.report["strategy"] == "handoff_lazy" and lazy.retrieval is not None  # tool support is known: a grant
    assert 'source_output_id "findings"' in lazy.content
    for who in (consumer(tools=None), consumer(tools=False), consumer(calls=0)):
        d = await deliver(REPORT, "Compare pricing.", settings=off, who=who)
        # every requirement is inside the excerpt, so it stands, but nothing is advertised or granted
        assert d.report["strategy"] == "handoff_excerpt" and d.retrieval is None, who
        assert "source_output_id" not in d.content and d.report["completeness"] == "sufficient"
        # the backend alone never turns an unknown model into a tool-capable one
        d = await deliver(REPORT, "Compare pricing.", who=who)
        assert d.report["strategy"] == "handoff_excerpt" and d.retrieval is None, who


async def test_an_excerpt_without_any_retrieval_path_needs_every_requirement_verified():
    nothing = config(backend_retrieval_enabled=False)
    plain = consumer(tools=False, calls=0)
    unverified = await deliver(REPORT, "Compare pricing and discuss zebras.", settings=nothing, who=plain)
    assert unverified.content == REPORT and unverified.report["fallback_reason"] == "no_retrieval_path"
    missing_id = await deliver(REPORT, "Compare pricing and report the SLA-99 terms.", settings=nothing, who=plain)
    assert missing_id.content == REPORT and missing_id.report["fallback_reason"] == "no_retrieval_path"


async def test_unresolved_requirements_without_a_path_say_so_when_the_original_cannot_fit():
    long_pricing = report(
        ("Overview", "Study."),
        ("Pricing", "\n".join(f"Tier pricing description for the {w} plan." * 3 for w in "abcdefghij")),
        ("Background", filler("background", 40)),
    )
    tight = config(
        backend_retrieval_enabled=False, retrieval_budget_tokens=20, delivery_mode="selective", full_output_fallback=False
    )
    d = await deliver(long_pricing, "Compare pricing.", settings=tight, who=consumer(tools=False, calls=0, context=1700))
    assert d.content.startswith("INCOMPLETE") and "Retrieve it" not in d.content and d.retrieval is None


async def test_a_retrieval_budget_too_small_for_what_the_task_needs_sends_the_full_output():
    long_pricing = report(
        ("Overview", "Study."),
        ("Pricing", "\n".join(f"Tier pricing description for the {w} plan." * 3 for w in "abcdefghij")),
        ("Background", filler("background", 40)),
        ("More", filler("more", 40)),
    )
    tight = config(retrieval_budget_tokens=20, delivery_mode="selective")
    d = await deliver(long_pricing, "Compare pricing.", settings=tight)
    assert d.content == long_pricing and d.report["fallback_reason"] == "requirement_not_satisfied"
    assert d.report["retrieved_tokens"] == 0 and d.report["requirements"] == []  # nothing of the abandoned excerpt counts
    forced = await deliver(
        long_pricing,
        "Compare pricing.",
        settings=config(retrieval_budget_tokens=20, full_output_fallback=False, delivery_mode="selective"),
    )
    assert forced.content.startswith("INCOMPLETE") and forced.report["requirements"][0]["status"] == "partially_sufficient"


async def test_contradictions_are_delivered_and_named():
    content = report(
        ("Overview", "Two ledgers."),
        ("Ledger A", "Closing stock: 40 units\n" + filler("a")),
        ("Notes", filler("notes", 30)),
        ("Ledger B", "Closing stock: 55 units\n" + filler("b")),
    )
    d = await deliver(content, "State the closing stock.")
    assert "40 units" in d.content and "55 units" in d.content and 'different values for "closing stock"' in d.content


async def test_a_term_the_original_never_mentions_is_flagged_not_invented():
    d = await deliver(REPORT, "Compare pricing and report the SLA-99 terms.")
    assert "does not mention SLA-99" in d.content
    assert any(r["status"] == "missing" for r in d.report["requirements"])


async def test_missing_negative_finding_constraint_date_and_evidence_are_all_delivered():
    content = report(
        ("Overview", "Audit trail."),
        ("A", "The vendor does not support single sign-on.\n" + filler("a")),
        ("B", "Launch date is 2027-01-15.\n" + filler("b")),
        ("C", "Exports must stay inside India.\n" + filler("c")),
        ("D", "Source: https://example.test/registry\n" + filler("d")),
    )
    d = await deliver(content, "Plan the launch around single sign-on and cite your sources.")
    for kept in ("does not support single sign-on", "must stay inside India", "example.test/registry"):
        assert kept in d.content, kept
    # a value of a section the task does not touch is left out of the handoff, but reported as omitted and retrievable
    assert "2027-01-15" not in d.content and d.report["omitted_sections"] and d.retrieval is not None
    unrelated = await deliver(content, "Plan the launch.")
    assert "must stay inside India" in unrelated.content and "2027-01-15" in unrelated.content
    assert "example.test/registry" not in unrelated.content and "single sign-on." not in unrelated.content


class Chooser:
    def __init__(self, reply: str | Exception) -> None:
        self.reply, self.calls = reply, 0

    def identity(self):
        return {"model": "chooser"}

    def fits(self, prompt):
        return True

    async def ask(self, prompt, *, agent_id, step_key, instructions=None):
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return SimpleNamespace(text=self.reply, input_tokens=5, output_tokens=2, cost=Decimal(0), usage_reported=True)


async def test_model_selection_is_cached_per_original_and_task():
    store, model = MemoryStore(), Chooser('{"keep": [3]}')
    # no word of the original says what this task needs: only then is the model asked
    first = await deliver(REPORT, "Ponder zebras.", store=store, extractor=model)
    again = await deliver(REPORT, "Ponder zebras.", store=store, extractor=model)
    assert "positioning is the budget choice" in first.content and first.content == again.content
    assert model.calls == 1 and again.report["cache"] == "hit" and first.report["compaction_usage_source"] == "provider"
    await deliver(REPORT, "Compare pricing.", store=store, extractor=model)
    assert model.calls == 1  # deterministic matching was enough
    await deliver(REPORT, "Ponder giraffes.", store=store, extractor=model)
    assert model.calls == 2  # a different task is not served another task's choice


@pytest.mark.parametrize("reply", [RuntimeError("down"), "not json", '{"keep": [999]}'], ids=["error", "text", "range"])
async def test_a_failing_or_invalid_compaction_model_sends_the_whole_output(reply):
    d = await deliver(REPORT, "Ponder zebras.", extractor=Chooser(reply))
    assert d.content == REPORT and d.report["fallback_reason"].startswith("compaction")


async def test_an_untrusted_stored_handoff_is_not_used():
    store = MemoryStore()
    dep = await dependency(store, REPORT)
    broken = SimpleNamespace(version_id=dep.sources[0].version_id, content=REPORT, step_key="s", handoff={"handoff_version": 99})
    comp = compactor(store)
    (d,) = await comp.compact(
        "step", ["b"], "Compare pricing.", [dep.__class__(dep.key, dep.text, dep.outputs, sources=(broken,))]
    )
    assert d.content == REPORT and d.report["handoff_validation"] == "failed"


async def test_values_beyond_200k_characters_are_never_truncated():
    from nexus.maf.workflow import _text

    huge = FINANCE + "\n\n## Appendix\n" + "filler line\n" * 25_000 + "FINAL MARKER 777"
    assert _text(huge) == huge and len(huge) > 200_000
    d = await deliver(huge, "Calculate revenue growth.")
    assert d.text == huge and "Previous-year revenue" in d.content
    assert d.report["original_tokens"] * 4 >= len(huge) and d.report["strategy"].startswith("handoff")


def test_requirements_follow_the_task_not_a_fixed_schema():
    found = requirements.extract("Compare three competitors based on pricing, features, market positioning and customer reviews.")
    texts = " | ".join(r.text for r in found)
    assert all(word in texts for word in ("pricing", "features", "market positioning", "customer reviews"))


@pytest.mark.parametrize(
    "task, whole",
    [
        ("Review the report and fix errors.", True),
        ("Translate this document into French.", True),
        ("Quote the findings verbatim.", True),
        ("Write a complete go-to-market report covering all channels.", False),
        ("Review customer sentiment and describe the whole market.", False),
        ("Draft a plan, then review it.", False),
        ("Summarise the report on pricing.", False),
        # ordinary downstream tasks: a selective handoff is enough
        ("Prepare an executive summary of the pricing strategy.", False),
        ("Identify the risks in the previous research.", False),
        ("Extract the technical constraints from the analysis.", False),
        ("Write a report using the research findings.", False),
        ("Compare the recommendations made by previous agents.", False),
        ("Create an implementation plan using the previous analysis.", False),
        ("Write a complete report on the findings.", False),
        ("Create a summary report of the key risks identified.", False),
        ("Review the pricing section of the report.", False),
        ("Review the risks in the original contract.", False),
        ("List all the risks mentioned in the document.", False),
        ("Translate the pricing section into French.", False),
        ("Write a plan and review it in light of costs.", False),
        # genuinely whole-source or exact-text operations
        ("Proofread the entire document.", True),
        ("Translate the complete document.", True),
        ("Translate it into French.", True),
        ("Rewrite the whole document.", True),
        ("Review every section of the original contract.", True),
        ("Reproduce the source verbatim.", True),
        ("Check every line of the original output.", True),
        ("Copy the output exactly as written.", True),
        ("Return the document unchanged.", True),
        ("Summarize the entire research.", True),
    ],
)
def test_whole_delivery_follows_what_the_task_does_with_the_source(task, whole):
    assert bool(relevance.classify(task, "findings").complete) is whole


async def test_a_dependency_that_matches_nothing_is_not_sent_whole_when_another_answers_the_task():
    store = MemoryStore()
    other = report(*((f"Topic {w}", filler(w, 20)) for w in ("alpha", "beta", "gamma", "delta")))
    deps = [await dependency(store, REPORT), await dependency(store, other, key="background")]
    answered, unmatched = await compactor(store).compact("step", ["b"], "Compare pricing.", deps)
    assert answered.report["strategy"] == "handoff_lazy"
    assert unmatched.report["strategy"] == "handoff_lazy" and len(unmatched.content) < len(other)
    assert "overview_only" in unmatched.report["task_needs"]


async def test_full_mode_changes_nothing():
    d = await deliver(REPORT, "Compare pricing.", settings=config(delivery_mode="full"))
    assert d.content == REPORT and d.report["fallback_reason"] == "full_delivery_mode"
    assert d.report["completeness"] == "complete_input"


async def test_without_a_path_or_a_judge_nothing_is_omitted_on_shared_words_alone():
    plain = consumer(tools=False, calls=0)
    # the backend counts as a way to recover what was left out
    d = await deliver(REPORT, "Compare pricing.", who=plain)
    assert d.report["strategy"] == "handoff_excerpt" and d.report["omitted_sections"] and d.retrieval is None
    # no recovery at all and a requirement that words alone cannot verify: everything is sent
    nothing = config(backend_retrieval_enabled=False)
    d = await deliver(REPORT, "Compare pricing and discuss zebras.", who=plain, settings=nothing)
    assert d.content == REPORT and d.report["fallback_reason"] == "no_retrieval_path"
    strict = config(backend_retrieval_enabled=False, relevance_guard="semantic")
    d = await deliver(REPORT, "Compare pricing.", who=plain, settings=strict)
    assert d.content == REPORT and d.report["fallback_reason"] == "relevance_unverifiable"
    opted_in = await deliver(REPORT, "Compare pricing and discuss zebras.", who=plain, settings=config(relevance_guard="lexical"))
    assert opted_in.report["strategy"] == "handoff_excerpt" and opted_in.report["omitted_sections"]


async def test_meaning_adds_what_shares_no_word_with_the_task():
    async def by_meaning(queries, agent_id, step_key, docs):
        at = docs[0].content.index("Acme positioning")
        return {queries[0]: [(docs[0].version_id, at, at + 40)]}

    d = await deliver(REPORT, "Compare pricing.", who=consumer(tools=False, calls=0), semantic=by_meaning)
    assert "positioning is the budget choice" in d.content and d.report["relevance_judge"] == "semantic"


async def test_a_value_that_was_never_written_is_reported_incomplete():
    from nexus.maf.context.engine import ContextEngine
    from nexus.maf.context.verify import summarise

    (d,) = await ContextEngine().resolve(["gone"], lambda _k: None, lambda _k, _v: None, str)
    assert "NOT AVAILABLE" in d.content and summarise([d])["completeness"] == "incomplete"
