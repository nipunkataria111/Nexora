"""Evidence-backed compact handoffs, their validation, and task-scoped contradictions."""

from dataclasses import replace

from nexus.maf.context import compact_handoff as ch
from nexus.maf.context import handoff_validation as hv
from nexus.maf.context import requirements as req
from nexus.maf.context.compaction import scope_fingerprint

V = "v1"
SRC = (
    "# Cafe study\n"
    "## Investment\nInitial investment is estimated at 40 lakh INR.\n"
    "## Revenue\nWe assume monthly revenue of 6 lakh INR.\nOpening date: 2027-01-15.\n"
    "## Costs\nOperating expenses are 3 lakh INR per month.\n"
    "## Branding\nThe logo is green.\n"
)


def q(text: str, **extra):
    return {"version": V, "quote": text, **extra}


def handoff(*proposals, missing=()):
    return ch.build("Evaluate financial feasibility", {V: SRC}, proposals, missing)


def good(claim="Investment is estimated at 40 lakh INR", quote="Initial investment is estimated at 40 lakh INR.", **kw):
    return {
        "category": "key_findings",
        "claim": claim,
        "quotes": [q(quote)],
        "confidence": "medium",
        "limitations": ["estimate"],
        **kw,
    }


def test_evidence_is_resolved_against_the_original_not_trusted():
    h = handoff(good(quotes=[q("Initial investment is estimated at 40 lakh INR.", start=9999)]))
    (e,) = h.items[0].supporting_evidence
    assert SRC[e.start : e.end] == e.source_quote and e.section_id == "Investment" and e.content_hash


def test_a_claim_without_locatable_evidence_is_rejected_and_counted():
    h = handoff(
        good(), good(claim="Revenue is 9 crore", quote="Revenue is 9 crore."), {"category": "risks", "claim": "x", "quotes": []}
    )
    assert len(h.items) == 1 and h.rejected_claims == 2


def test_duplicate_claims_are_merged():
    assert len(handoff(good(), good()).items) == 1


def test_a_grounded_complete_handoff_is_accepted():
    h = handoff(good(), good("Operating expenses are 3 lakh INR per month", "Operating expenses are 3 lakh INR per month."))
    wanted = req.extract("investment and operating expenses")
    result = hv.validate(h, {V: SRC}, wanted)
    assert result.accepted, result.issues
    assert {r["status"] for r in result.requirements} == {"satisfied"}


def test_unsupported_number_is_rejected():
    h = handoff(good(claim="Investment is estimated at 45 lakh INR"))
    assert any(i.check == "exact_value" for i in hv.validate(h, {V: SRC}, ()).issues)


def test_wrong_unit_is_not_a_match():
    h = handoff(good(claim="Investment is estimated at 40 crore INR"))
    assert any(i.check == "exact_value" for i in hv.validate(h, {V: SRC}, ()).issues)


def test_wrong_date_and_identifier_are_rejected():
    ev = "Opening date: 2027-01-15."
    h = handoff(good("Opening date is 2027-02-15", ev))
    assert any(i.check == "exact_value" for i in hv.validate(h, {V: SRC}, ()).issues)


def test_changed_source_hash_and_invalid_references_fail_grounding():
    h = handoff(good())
    assert hv.validate(h, {V: SRC + "changed"}, ()).failed("grounding")
    assert hv.validate(h, {}, ()).failed("grounding")
    bad = replace(h.items[0].supporting_evidence[0], end=10**6)
    assert hv.validate(replace(h, items=(replace(h.items[0], supporting_evidence=(bad,)),)), {V: SRC}, ()).failed("grounding")
    changed = replace(h.items[0].supporting_evidence[0], source_quote="something else")
    assert hv.validate(replace(h, items=(replace(h.items[0], supporting_evidence=(changed,)),)), {V: SRC}, ()).failed("grounding")


def test_an_estimate_stated_as_fact_is_flagged_but_a_hedged_claim_is_not():
    plain = handoff(good(claim="Initial investment is 40 lakh INR", limitations=[]))
    assert hv.validate(plain, {V: SRC}, ()).failed("assumption")
    hedged = handoff(good())
    assert not hv.validate(hedged, {V: SRC}, ()).failed("assumption")


def test_missing_information_is_not_reported_as_known():
    src = "# S\n## Rent\nMonthly rent is unknown.\n"
    h = ch.build(
        "t", {V: src}, [{"category": "key_findings", "claim": "Monthly rent is 50000", "quotes": [q("Monthly rent is unknown.")]}]
    )
    assert hv.validate(h, {V: src}, ()).failed("assumption")


def test_requirement_completeness_is_never_established_by_a_keyword_alone():
    h = handoff(good("Costs are discussed", "Operating expenses are 3 lakh INR per month."))
    status = hv.validate(h, {V: SRC}, req.extract("revenue growth percentage"))
    assert not status.accepted and status.requirements[0]["status"] in ("missing", "unverified", "partial")


def test_a_requirement_the_output_lacks_is_missing_and_blocks_acceptance():
    h = handoff(good(), missing=("OPS-117",))
    res = hv.validate(h, {V: SRC}, req.extract("Report on OPS-117"))
    assert not res.accepted and res.requirements[0]["status"] == "missing"


def test_both_sides_of_a_genuine_conflict_must_be_cited():
    src = "# S\n## Budget\nTotal budget: 40 lakh\n## Plan\nTotal budget: 50 lakh\n"
    one = ch.build(
        "t",
        {V: src},
        [
            {
                "category": "key_findings",
                "claim": "Total budget is 40 lakh",
                "quotes": [q("Total budget: 40 lakh")],
                "limitations": ["conflict"],
            }
        ],
    )
    assert hv.validate(one, {V: src}, ()).failed("contradiction")
    both = ch.build(
        "t",
        {V: src},
        [
            {
                "category": "key_findings",
                "claim": "Total budget is 40 lakh in one place, 50 lakh in another",
                "quotes": [q("Total budget: 40 lakh"), q("Total budget: 50 lakh")],
                "limitations": ["conflict"],
            }
        ],
    )
    assert not hv.validate(both, {V: src}, ()).failed("contradiction")


def test_repair_drops_only_ungrounded_claims_never_for_missing_requirements():
    h = handoff(good(), good(claim="Revenue is 99 lakh INR", quote="We assume monthly revenue of 6 lakh INR."))
    res = hv.validate(h, {V: SRC}, req.extract("churn"))
    assert hv.repair_candidates(res, h) == [1]


def test_fingerprint_changes_with_task_source_generator_or_policy():
    h = handoff(good())
    base = ch.fingerprint(h, "r1", "1")
    assert base == ch.fingerprint(h, "r1", "1")
    assert (
        len(
            {
                base,
                ch.fingerprint(h, "r2", "1"),
                ch.fingerprint(h, "r1", "2"),
                ch.fingerprint(replace(h, generator="m2"), "r1", "1"),
            }
        )
        == 4
    )
    other = ch.build("t", {V: SRC + "x"}, [good()])
    assert ch.fingerprint(other, "r1", "1") != base


def test_render_cites_offsets_and_marks_what_is_missing():
    text = ch.render(handoff(good(), missing=("tax rate",)))
    assert "[" in text and "tax rate" in text and "do not guess" in text


# --- contradictions are about one fact, not one word -------------------------------------------------------------------------


def test_unrelated_repeated_generic_labels_are_not_contradictions():
    text = "# Staffing\nClaim: 3 hires\n# Premises\nClaim: 12 seats\n# Security\nFix: 2 days\n# Billing\nFix: 5 days\n"
    assert req.contradictions([text]) == []


def test_the_same_fact_with_different_numbers_is_a_conflict_and_units_matter():
    assert req.contradictions(["Total budget: 40 lakh\n", "Total budget: 50 lakh\n"])[0]["label"] == "total budget"
    assert req.contradictions(["Lead time: 5 days\nLead time: 5 hours\n"]) == []
    same_section = "# A\nProblem: 3 defects\nProblem: 4 defects\n"
    (found,) = req.contradictions([same_section])
    assert found["section"] == "a" and len(found["values"]) == 2


# --- scope ---------------------------------------------------------------------------------------------------------------


def test_scope_fingerprint_differs_for_materially_different_tasks_and_is_stable():
    a, b = req.task_scope("Evaluate the cafe investment."), req.task_scope("List the staffing risks.")
    assert scope_fingerprint(a) == scope_fingerprint(req.task_scope("Evaluate the cafe investment."))
    assert scope_fingerprint(a) != scope_fingerprint(b)


def test_one_statement_with_several_numbers_is_not_a_conflict_with_itself():
    text = "Prepared: 2024-07-23 · Geography: Pune · Period: 2024–2030\nCAGR: 11.05% (2025-2034)\n"
    assert req.contradictions([text]) == []
    steps = "Normal path: 1. open 2. pay 3. leave\nNormal path: 1. book 2. pay\nLinked rec: REC-02, REC-05\nLinked rec: REC-03\n"
    assert req.contradictions([steps]) == []


def test_amounts_written_with_thousands_separators_are_matched():
    src = "# Costs\n| Rent | ₹60,000 | ₹80,000 |\nBudget is ₹1,20,000 per year.\n"
    h = ch.build(
        "t",
        {V: src},
        [{"category": "key_findings", "claim": "| Rent | ₹60,000 | ₹80,000 |", "quotes": [q("| Rent | ₹60,000 | ₹80,000 |")]}],
    )
    assert not hv.validate(h, {V: src}, ()).failed("exact_value")
