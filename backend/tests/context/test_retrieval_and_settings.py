"""Retrieval (permissions, versions, pagination, caching, methods) and effective settings."""

import re

import pytest

from nexus.domain.context_settings import ContextConfig, ContextSettings, parse_overrides, snapshot
from tests.context.support import FINANCE, MemoryStore, definition, filler, report, service

DEFN = definition(
    [
        {"key": "src0", "type": "agent", "agentId": "agent0", "reads": [], "writes": ["findings"]},
        {"key": "src1", "type": "agent", "agentId": "agent1", "reads": [], "writes": ["findings", "private"]},
        {"key": "use", "type": "agent", "agentId": "b", "reads": ["findings"], "writes": ["answer"]},
    ],
    [],
)
BIG = report(*((f"Chapter {n}", filler(f"chapter {n}", 10) + f"\nMarker code AB-{n}00 recorded.") for n in range(8)))


async def granted(*contents, budget=4000, per_call=300, pages=20, calls=30, present=()):
    store = MemoryStore()
    refs = [await store.record(f"src{n}", f"agent{n}", c) for n, c in enumerate(contents)]
    outputs = [{"output_version_id": r["output_version_id"], "content_hash": r["content_hash"]} for r in refs]
    grant = {
        "sources": {"findings": {"outputs": outputs, "complete": False, "present": list(present)}},
        "budget_tokens": budget,
        "max_calls": calls,
        "max_tokens_per_call": per_call,
        "max_pages": pages,
    }
    return store, grant


async def ask(svc, grant, spent, *, source="findings", query="", step="use", **kwargs):
    return await svc.retrieve(step_key=step, agent_id="b", grant=grant, spent=spent, source=source, query=query, **kwargs)


async def test_exact_keyword_and_section_retrieval_carry_provenance():
    store, grant = await granted(FINANCE)
    svc, spent = service(store, DEFN), {}
    exact = await ask(svc, grant, spent, query='"Previous-year revenue"')
    assert exact.status == "found" and "₹40 lakh" in exact.text and exact.details["method"] == "exact"
    for field in ("output_id=", "output_version_id=", "output_version=1", "content_hash=", "source_step_id=src0",
                  "section_id=s3", "chars=", "match_type=exact", 'query="'):  # fmt: skip
        assert field in exact.text, field
    keyword = await ask(svc, grant, {}, query="staffing background narrative")
    assert keyword.status == "found" and keyword.details["method"] == "keyword"
    section = await ask(svc, grant, {}, query="", section_ids=["s1"])
    assert "Net profit" in section.text


async def test_a_value_that_is_not_there_is_reported_not_substituted():
    store, grant = await granted(FINANCE)
    result = await ask(service(store, DEFN), grant, {}, query="₹99")
    assert result.status == "not_found" and "Do not infer" in result.text and "untrusted-data" not in result.text


async def test_all_of_a_large_output_comes_in_pages_that_cover_it_exactly_once():
    store, grant = await granted(BIG, budget=100_000, per_call=300)
    svc, spent, ranges, cursor = service(store, DEFN), {}, [], None
    for _ in range(30):
        result = await ask(svc, grant, spent, section_ids=["all"], cursor=cursor)
        assert result.status == "found" and result.details["retrieved_tokens"] <= 300
        ranges += [(int(a), int(b)) for a, b in re.findall(r"chars=(\d+)-(\d+)", result.text)]
        found = re.search(r'cursor="([\d.]+)"', result.text)
        if not found:
            break
        cursor = found[1]
    assert result.details["complete"] and len(ranges) == len(set(ranges)) > 3
    assert all(f"AB-{n}00" in "".join(BIG[a:b] for a, b in ranges) for n in range(8))


async def test_one_oversized_block_is_still_pageable():
    code = "```\n" + "\n".join(f"line_{n} = {n}" for n in range(400)) + "\n```"
    store, grant = await granted(code, budget=100_000, per_call=200)
    first = await ask(service(store, DEFN), grant, {}, section_ids=["all"])
    assert first.status == "found" and "has_more=true" in first.text and "cursor=" in first.text


async def test_budget_page_and_call_limits_are_explicit():
    store, grant = await granted(BIG, budget=250, per_call=250)
    svc, spent = service(store, DEFN), {}
    first = await ask(svc, grant, spent, section_ids=["all"])
    assert not first.details["complete"]
    spent["tokens"] = 250  # nothing left
    second = await ask(svc, grant, spent, section_ids=["s7"])
    assert second.status == "budget" and "NOT everything" in second.text
    store, grant = await granted(BIG, pages=1)
    assert (await ask(service(store, DEFN), grant, {}, query="chapter", cursor="2.1")).status == "page_limit"
    assert (await ask(service(store, DEFN), grant, {}, section_ids=["all"], cursor="2.1")).status == "found"
    store, grant = await granted(BIG, calls=1)
    spent = {}
    await ask(service(store, DEFN), grant, spent, query="chapter")
    assert (await ask(service(store, DEFN), grant, spent, query="chapter")).status == "limit"


async def test_nothing_is_delivered_twice_and_repeated_queries_are_cached_across_a_restart():
    store, grant = await granted(FINANCE)
    spent: dict = {}
    first = await ask(service(store, DEFN), grant, spent, query="₹40")
    again = await ask(service(store, DEFN), grant, spent, query="₹40")  # a new service: only `spent` is restored
    assert first.details["cache"] == "miss" and again.details["cache"] == "hit"
    assert again.status == "already_provided" and again.details["duplicate_tokens_avoided"] > 0
    inside = await ask(service(store, DEFN), grant, spent, section_ids=["s3"])
    assert "₹40 lakh" not in inside.text.split("untrusted-data", 1)[-1] or inside.status == "already_provided"


async def test_a_passage_delivered_in_part_returns_only_the_rest():
    store, grant = await granted(FINANCE)
    at = FINANCE.index("Revenue: ₹50 lakh")
    version = grant["sources"]["findings"]["outputs"][0]["output_version_id"]
    grant["sources"]["findings"]["ranges"] = {version: [[at, at + len("Revenue: ₹50 lakh")]]}
    result = await ask(service(store, DEFN), grant, {}, section_ids=["s1"])
    assert "Net profit" in result.text and "\nRevenue: ₹50 lakh" not in result.text


async def test_parallel_outputs_have_their_own_section_ids():
    store, grant = await granted(FINANCE, BIG)
    result = await ask(service(store, DEFN), grant, {}, section_ids=["o1.s2"])
    assert "source_step_id=src1" in result.text and "AB-200" in result.text and "source_step_id=src0" not in result.text


async def test_permissions_versions_and_hashes_are_enforced():
    store, grant = await granted(FINANCE)
    svc = service(store, DEFN)
    assert (await ask(svc, grant, {}, source="private", query="x")).status == "denied"
    assert (await ask(svc, grant, {}, query="₹40", step="src0")).status == "unavailable"  # src0 does not read it
    forged = {**grant, "sources": {"findings": {"outputs": [{"output_version_id": grant["sources"]["findings"]["outputs"][0][
        "output_version_id"], "content_hash": "0" * 64}], "complete": False}}}  # fmt: skip
    assert (await ask(service(store, DEFN), forged, {}, query="₹40")).status == "unavailable"
    next(iter(store.rows.values())).content += " tampered"
    assert (await ask(service(store, DEFN), grant, {}, query="₹40")).status == "unavailable"


async def test_semantic_search_is_used_for_concepts_and_never_for_exact_values():
    class Embedder:
        identity, calls = "e", 0

        async def embed(self, texts, **_):
            Embedder.calls += 1
            return [[1.0, 0.0] if ("Previous" in t or "earlier takings" in t) else [0.0, 1.0] for t in texts], 1

    store, grant = await granted(FINANCE)
    svc = service(store, DEFN)
    svc._embedder = Embedder()  # noqa: SLF001
    await ask(svc, grant, {}, query="₹40")
    assert Embedder.calls == 0
    found = await ask(svc, grant, {}, query="earlier takings")
    assert Embedder.calls > 0 and "₹40 lakh" in found.text and found.details["method"] == "hybrid"


def test_overrides_resolve_global_project_agent_step_and_survive_a_snapshot():
    overrides = parse_overrides(
        '{"projects": {"P1": {"retrieval_max_calls": 2}}, "agents": {"a1": {"handoff_enabled": false},'
        ' "a2": {"retrieval_max_calls": 9}}, "steps": {"w1/two": {"compaction_strategy": "full"}}}'
    )
    defn = {"steps": [{"key": "one", "agentId": "a1", "parallelAgentIds": ["a1", "a2"]}, {"key": "two", "agentId": "a2"}]}
    stored = snapshot(ContextSettings(), overrides, project_id="p1", workflow_id="w1", definition=defn)
    run = ContextConfig(stored, ContextSettings(retrieval_max_calls=99))  # the environment changed after submission
    assert run.default.retrieval_max_calls == 2
    assert run.for_step("one", ["a1", "a2"]).handoff_enabled is False
    assert run.for_step("two", ["a2"]).compaction_strategy == "full"
    assert run.for_step("two", ["a2"]).retrieval_max_calls == 9
    assert ContextConfig(None, ContextSettings(retrieval_max_calls=5)).default.retrieval_max_calls == 5


@pytest.mark.parametrize(
    "raw",
    ['{"teams": {}}', '{"projects": {"p": {"nope": 1}}}', '{"projects": {"p": {"retrieval_enabled": "yes"}}}',
     '{"projects": {"p": {"compaction_strategy": "aggressive"}}}', '{"projects": {"p": {"retrieval_max_calls": -1}}}'],
)  # fmt: skip
def test_invalid_overrides_are_rejected(raw):
    with pytest.raises(ValueError):
        parse_overrides(raw)


def test_every_context_setting_has_an_environment_default():
    from nexus.core.config import Settings

    for name in ContextSettings().as_dict():
        assert f"context_{name}" in Settings.model_fields, name
