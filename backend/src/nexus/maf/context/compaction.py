"""Workflow-output compaction: what each upstream agent output looks like for the step that is about to read it.

Delivery modes (`context_delivery_mode`): `full` sends every value as written; `balanced` sends the part of the structured
handoff relevant to the task, the relevant sections and what the task still requires; `selective` (opt-in) sends the minimum
and relies on retrieval for the rest. Per dependency that gives one of four strategies:
  full             exactly as written
  lossless         only repetition and layout removed
  handoff_excerpt  the task-relevant handoff plus what THIS task requires (fetched by the backend)
  handoff_lazy     the same, and the receiving model may also fetch the rest (`retrieve_agent_output`)
A validated handoff is delivered whatever it saves; estimated savings are reported, never a condition.
Anything uncertain (the task works on the whole source, nothing to judge omissions by, invalid handoff, failed compaction
model, unsatisfied requirement) sends the full value and records why. State and originals never change.

Only values that came from stored agent outputs are touched. Workflow inputs, tool results and human answers pass unchanged.
"""

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, replace
from typing import Any

import structlog

from nexus.application.tracing import NOOP_OBSERVATION, Observation
from nexus.domain.context_settings import ContextConfig, ContextSettings
from nexus.maf.context import (
    compact_handoff,
    contract,
    delivery,
    handoff_validation,
    judge,
    planner,
    relevance,
    requirements,
    task_inference,
    verify,
)
from nexus.maf.context.engine import Dependency
from nexus.maf.context.model_assist import Extractor, Full, ModelAssist, Record, SelectionCache, plain_record
from nexus.maf.context.policy import CompactionPolicy, ConsumerProfile, dependency_budget, expected_overhead
from nexus.maf.context.reduction import reduce_text, share_repeated_blocks
from nexus.maf.context.units import MIN_UNITS
from nexus.maf.prompt_metrics import estimated_tokens

log = structlog.get_logger()


def scope_fingerprint(scope: requirements.TaskScope) -> str:
    """Deterministic identity of what the task requires: a plan made for one task is never reused for a different one."""
    raw = json.dumps([[r.text, sorted(r.words), list(r.terms)] for r in scope.requirements])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


EXCERPTS = ("handoff_excerpt", "handoff_lazy")
_SHADOW_COPIED = (
    "task_confidence", "task_inference_method", "task_fingerprint", "task_signals", "task_inference_tokens",
    "compaction_input_tokens", "compaction_output_tokens", "handoff_claims", "handoff_check",
)  # fmt: skip
_COMPACT_CATEGORY = {
    "facts": "key_findings", "evidence": "key_findings", "important_details": "key_findings", "citations": "key_findings",
    "decisions": "decisions", "constraints": "constraints", "assumptions": "assumptions", "risks": "risks",
    "unresolved_questions": "unresolved_questions",
}  # fmt: skip


def _sent_whole(record: Record, reason: str) -> None:
    """Nothing of an abandoned excerpt counts: the whole value is what the agent gets."""
    record.fallback_reason = reason
    record.delivery_mode = "full"  # what is delivered, whatever the configured mode
    record.retained_original_tokens, record.retention_ratio = record.original_tokens, 1.0
    record.excerpt_overhead_tokens = record.meaningful_omitted_chars = 0
    record.requirements, record.contradictions = [], []
    record.retrieved_tokens = record.retrieval_calls = record.expected_overhead_tokens = 0
    record.omitted_sections, record.incomplete = [], False


class OutputCompactor:
    def __init__(
        self,
        policy: CompactionPolicy,
        consumers: Mapping[str, ConsumerProfile],
        run_id: str,
        *,
        config: ContextConfig | None = None,
        cache: SelectionCache | None = None,
        extractor: Extractor | None = None,
        trace: Observation = NOOP_OBSERVATION,
        halted: Callable[[], str | None] = lambda: None,
        semantic: judge.Semantic | None = None,
        activity: Callable[[str], list[dict[str, Any]]] | None = None,  # model-initiated retrievals of a step
    ) -> None:
        self._policy, self._consumers, self._run = policy, dict(consumers), run_id
        self._config = config or ContextConfig()
        self._assist = ModelAssist(policy, run_id, extractor, cache)
        self._extractor, self._trace, self._halted = extractor, trace, halted
        self._semantic, self._activity = semantic, activity

    def settings_for(self, step_key: str, agent_ids: Sequence[str]) -> ContextSettings:
        return self._config.for_step(step_key, agent_ids)

    def retrievals(self, step_key: str) -> list[dict[str, Any]]:
        return [] if self._activity is None else self._activity(step_key)

    async def compact(
        self,
        step_key: str,
        agent_ids: Sequence[str],
        request: str,
        dependencies: Sequence[Dependency],
        *,
        may_select: bool = True,
    ) -> list[Dependency]:
        """The same dependencies, in order, with `sent` set where less than the full value is enough."""
        try:
            return await self._compact(step_key, list(agent_ids), request, list(dependencies), may_select)
        except Exception as e:  # noqa: BLE001 - compaction is optional: the originals are always a correct request
            log.warning("context_compaction_failed", step_key=step_key, error_type=type(e).__name__)
            return self._as_they_are(step_key, list(agent_ids), list(dependencies), f"compaction_error:{type(e).__name__}")

    def _as_they_are(self, step_key: str, agent_ids: list[str], deps: list[Dependency], reason: str) -> list[Dependency]:
        mode = self.settings_for(step_key, agent_ids).delivery_mode
        records = {i: plain_record(d, step_key, agent_ids, mode, reason) for i, d in enumerate(deps)}
        for record in records.values():
            record.completeness = verify.completeness_of(asdict(record))
        self._report(step_key, records, None, sum(r.final_tokens for r in records.values()))
        return [replace(d, report=asdict(records[i])) for i, d in enumerate(deps)]

    async def _compact(
        self, step_key: str, agent_ids: list[str], request: str, deps: list[Dependency], may_select: bool
    ) -> list[Dependency]:
        cfg = self.settings_for(step_key, agent_ids)
        if not cfg.compaction_enabled or cfg.compaction_strategy == "full" or cfg.delivery_mode == "full":
            reason = "full_delivery_mode" if cfg.compaction_enabled else "compaction_disabled"
            return self._as_they_are(step_key, agent_ids, deps, reason)
        consumers = [self._consumers[a] for a in agent_ids if a in self._consumers]
        budget = dependency_budget(self._policy, consumers, request)
        sent: dict[int, str] = {}
        records: dict[int, Record] = {}
        grants: dict[int, dict[str, Any]] = {}
        for i, d in enumerate(deps):
            if not d.outputs or d.duplicate_of is not None:
                continue
            tokens = estimated_tokens(len(d.text))
            record = Record(
                d.key, [r["output_version_id"] for r in d.outputs], step_key, agent_ids, len(d.text), tokens,
                output_hashes=[r.get("content_hash", "") for r in d.outputs], reduced_tokens=tokens,
                delivery_mode=cfg.delivery_mode,
            )  # fmt: skip
            records[i], sent[i] = record, d.text
            # Lossless reduction can retain its existing size threshold.
            if tokens >= cfg.compaction_min_tokens:
                sent[i] = reduce_text(d.text)
                record.reduced_tokens = estimated_tokens(len(sent[i]))
                if sent[i] != d.text:
                    record.strategy = "lossless"

        def total() -> int:
            return sum(estimated_tokens(len(sent.get(i, d.content))) for i, d in enumerate(deps))

        room = cfg.retrieval_budget_tokens  # shared by every dependency of this step
        # an optional size floor (off by default): otherwise relevance and the net saving decide
        floor = 0 if cfg.delivery_mode == "selective" else cfg.compaction_select_min_tokens
        for i in sorted(records, key=lambda n: -records[n].reduced_tokens):  # largest first
            record = records[i]
            over = budget is not None and total() > budget
            try:
                if cfg.compaction_strategy == "lossless" or not cfg.handoff_enabled:
                    raise Full("excerpts_disabled")
                if not may_select:
                    raise Full("selection_not_allowed_for_routers")
                if not over and record.reduced_tokens < floor:
                    raise Full("below_selection_threshold")
                spare = None if budget is None else budget - (total() - record.reduced_tokens)
                others = [d.text for n, d in enumerate(deps) if n != i]
                sent[i], grant = await self._excerpt(
                    deps[i], record, cfg, consumers, request, max(0, room), spare, over, others, bool(grants)
                )
                room -= record.retrieved_tokens
                if grant is not None:
                    grants[i] = grant
            except Full as why:
                _sent_whole(record, str(why))
            except Exception as e:  # noqa: BLE001
                _sent_whole(record, f"compaction_error:{type(e).__name__}")

        earlier: list[tuple[str, str]] = []
        for i, d in enumerate(deps):
            if i not in sent:
                continue
            shared = share_repeated_blocks(sent[i], earlier, self._policy.shared_block_min_chars)
            if shared != sent[i] and records[i].strategy == "full":
                records[i].strategy = "lossless"
            earlier.append((d.key, shared))
            sent[i] = shared
            records[i].final_tokens = estimated_tokens(len(shared))
            records[i].delivered_chars = len(shared)
            records[i].net_savings_tokens = (
                (records[i].original_tokens - records[i].final_tokens) * max(1, len(agent_ids))
                - records[i].expected_overhead_tokens
                - records[i].compaction_input_tokens
                - records[i].compaction_output_tokens
            )

        self._across_dependencies(records)
        everything = dict(records)
        for i, d in enumerate(deps):
            if i not in records:
                reason = "unavailable" if d.unavailable else "duplicate_input" if d.duplicate_of else "not_an_agent_output"
                everything[i] = plain_record(d, step_key, agent_ids, cfg.delivery_mode, reason)
        for record in everything.values():
            record.completeness = verify.completeness_of(asdict(record))
        if cfg.delivery_mode == "shadow":
            return self._shadowed(step_key, agent_ids, deps, everything, budget)
        self._report(step_key, everything, budget, total())
        result = [replace(d, sent=sent[i]) if i in sent and sent[i] != d.text else d for i, d in enumerate(deps)]
        for i, record in everything.items():
            result[i] = replace(result[i], report=asdict(record))
        return self._grant(result, records, grants, cfg, consumers, max(0, room))

    def _shadowed(
        self, step_key: str, agent_ids: list[str], deps: list[Dependency], found: Mapping[int, Record], budget: int | None
    ) -> list[Dependency]:
        """Shadow mode: everything was worked out and validated, nothing of it is delivered. Records what WOULD have gone."""
        records = {}
        for i, d in enumerate(deps):
            record = plain_record(d, step_key, agent_ids, "shadow", "shadow_mode")
            if (would := found.get(i)) is not None:
                record.shadow = {
                    "strategy": would.strategy, "final_tokens": would.final_tokens,
                    "net_savings_tokens": would.net_savings_tokens,
                    "fallback_reason": would.fallback_reason, "task_confidence": would.task_confidence,
                    "retention_ratio": would.retention_ratio, "handoff_check": would.handoff_check,
                    "estimated": True,
                }  # fmt: skip
                for name in _SHADOW_COPIED:
                    setattr(record, name, getattr(would, name))
            record.completeness = verify.completeness_of(asdict(record))
            records[i] = record
        self._report(step_key, records, budget, sum(r.final_tokens for r in records.values()))
        return [replace(d, report=asdict(records[i])) for i, d in enumerate(deps)]

    def _tool_capable(self, cfg: ContextSettings, consumers: Sequence[ConsumerProfile], *, trusted: bool) -> bool:
        """`trusted`: omission would rest on the model's tool alone, so its tool support must be KNOWN, not merely not denied."""
        if not cfg.retrieval_enabled or not cfg.retrieval_max_calls or not consumers:
            return False
        return all(c.retrieval_calls > 0 and (c.tools is True if trusted else c.tools is not False) for c in consumers)

    async def _excerpt(
        self,
        d: Dependency,
        record: Record,
        cfg: ContextSettings,
        consumers: Sequence[ConsumerProfile],
        request: str,
        room: int,
        spare: int | None,
        over: bool,
        others: Sequence[str],
        offered: bool,
    ) -> tuple[str, dict[str, Any] | None]:
        """(what to send, retrieval grant or None). Raises Full when the whole value must go. `others`: the step's other
        upstream values."""
        if not consumers:
            raise Full("unknown_consumer")
        if self._halted():
            raise Full("run_stopping")
        # No retrieval path is not a reason by itself: _plan() delivers an excerpt without one only when every requirement of
        # the task is verifiably present in it (`no_retrieval_path` otherwise).
        # What this agent is doing is INFERRED (task_inference): an optional override, else its own specific instructions together
        # with the request, else the request. Role descriptions and broad instructions add no requirement and no whole-source
        # reading. Low confidence (nothing specific to select by) sends the whole value.
        task_ctx = self._infer(cfg, consumers, request, d)
        record.task_confidence, record.task_inference_method = task_ctx.confidence, task_ctx.inference_method
        record.task_fingerprint, record.task_signals = task_ctx.fingerprint, list(task_ctx.signals)
        record.task_inference_tokens = estimated_tokens(len(task_ctx.objective))
        scope = requirements.task_scope(task_ctx.objective)
        if task_ctx.confidence == "low" or not scope.determined:
            raise Full("task_scope_unknown")
        wanted, task = scope.requirements, task_ctx.objective
        needs = relevance.classify(task, d.key)
        record.task_needs = needs.as_list()
        if not over and needs.complete:
            raise Full("task_needs_whole_output")
        docs = self._docs(d)
        if sum(len(x.parts) for x in docs) < MIN_UNITS or not any(x.analysis.units for x in docs):
            raise Full("not_separable")
        elsewhere = any(requirements.matches(r, line) for text in others for line in text.splitlines() for r in wanted)
        extractor = None if self._extractor is None else self._extractor.identity()
        capable = [self._tool_capable(cfg, consumers, trusted=t) for t in (True, False)]
        key = delivery.cache_key(
            d, task, scope_fingerprint(scope), cfg.as_dict(), self._policy.as_dict(), extractor, capable, room, spare, over,
            sorted(others), self._semantic is not None,
            task_inference.text_fingerprint(request), [task_inference.text_fingerprint(c.instructions) for c in consumers],
            task_ctx.fingerprint, task_ctx.confidence, compact_handoff.SCHEMA_VERSION, handoff_validation.POLICY_VERSION,
            task_inference.INFERENCE_VERSION,
        )  # fmt: skip
        stored = await self._assist.lookup(docs[0].version_id, key)
        plan = None
        if stored is not None and stored["status"] == "accepted":
            plan = delivery.restore(stored["selection"], docs, record)
        if plan is not None:
            record.cache = "hit"
        else:
            record.cache = "miss"
            plan, reusable = await self._plan(
                d, docs, record, cfg, consumers, request, task, needs, wanted, room, spare, over, others, elsewhere
            )
            absent = tuple(t for r in wanted for t in r.terms if not any(requirements.matches(r, x) for x in (d.text, *others)))
            plan = replace(plan, absent=absent)
            if reusable and not self._halted():  # a decision made while a judge was failing is not kept
                await self._assist.remember(docs[0].version_id, key, record, delivery.stored_form(plan, record))

        result, grant, omitted_chars = delivery.render(d, docs, plan, record)
        delivered = estimated_tokens(len(result))
        record.expected_overhead_tokens = expected_overhead(
            cfg, tool=plan.tool, omitted_tokens=estimated_tokens(omitted_chars), delivered_tokens=delivered, offered=offered
        ) * max(1, len(consumers))
        # Measured, never a gate: a validated task-specific handoff is delivered whatever it saves, and the tool definition
        # and expected re-fetch cost are reported (net_savings_tokens), not a reason to send the whole value.
        # Decided by the ORIGINAL content the result holds (not by section markers, and not counting what the excerpt adds)
        if record.meaningful_omitted_chars <= 0:
            raise Full("nothing_omitted")  # only layout or generated text differs: this IS the whole value
        record.proposed_retention_ratio = record.retention_ratio
        fits_whole = spare is None or record.reduced_tokens <= spare  # a value that cannot be sent whole stays an excerpt
        if fits_whole and (record.retention_ratio or 0.0) > cfg.compaction_max_retention_ratio + 1e-9:
            raise Full("excerpt_too_large")  # keeping this much of it is not selective: send the original, whole
        record.proposed_retention_ratio = None
        record.strategy = "handoff_lazy" if plan.tool else "handoff_excerpt"
        return result, grant

    async def _plan(
        self,
        d: Dependency,
        docs: Sequence[planner.Doc],
        record: Record,
        cfg: ContextSettings,
        consumers: Sequence[ConsumerProfile],
        request: str,
        task: str,
        needs: relevance.TaskNeeds,
        wanted: Sequence[requirements.Requirement],
        room: int,
        spare: int | None,
        over: bool,
        others: Sequence[str],
        elsewhere: bool,
    ) -> tuple[delivery.Plan, bool]:
        """Handoff selection for this task (by words and, where available, meaning or a model), then missing-information
        detection and backend retrieval. (plan, whether it may be reused)."""
        for doc, source in zip(docs, d.sources, strict=True):
            await self._load_handoff(doc, source, record, cfg, consumers)
        step = record.consumer_step_key
        meaning, searched = await judge.by_meaning(self._semantic, wanted, docs, task, cfg, consumers[0].agent_id, step)
        backend = cfg.backend_retrieval_enabled  # the backend fetches missing ranges: no model tool, works with any model
        model_retrieval = self._tool_capable(
            cfg, consumers, trusted=True
        )  # only where tool support is KNOWN, not merely not denied
        recoverable = backend or model_retrieval
        chosen: dict[str, frozenset[int]] = {}
        failure: str | None = None
        asked = cfg.handoff_generation == "model" or over or not judge.omission_justified(cfg, bool(searched), recoverable)
        if asked:
            chosen, failure = await judge.ask_model(self._assist, docs, record, consumers, request, task, over)
        tied = bool(chosen) or needs.gist or any(meaning.values())
        for doc in docs:
            if not doc.analysis.units:
                doc.kept = [(0, len(doc.content))]
                continue
            if cfg.task_aware_compaction:
                keep, found = relevance.select(
                    doc, wanted, needs,
                    balanced=cfg.delivery_mode != "selective", preserve_values=cfg.handoff_preserve_values,
                )  # fmt: skip
                tied = tied or found
            else:
                keep = [*contract.critical_ranges(doc.handoff, preserve_values=cfg.handoff_preserve_values)]
                keep += relevance.opening(doc)
            if needs.gist:
                keep += relevance.digest(doc)
            keep += [(a, b) for hits in meaning.values() for v, a, b in hits if v == doc.version_id]
            doc.kept = requirements.merge([*keep, *self._chosen(doc, chosen)])

        state = planner.resolve(docs, wanted, retrieve=backend, budget_tokens=room, semantic=meaning)
        record.requirements = state.requirements if cfg.completeness_validation else []
        record.retrieved_tokens = state.retrieved_tokens
        record.retrieval_calls = state.retrieval_calls
        if not state.checkable and not tied:
            if not asked:
                chosen, failure = await judge.ask_model(self._assist, docs, record, consumers, request, task, over)
                for doc in docs:
                    doc.kept = requirements.merge([*doc.kept, *self._chosen(doc, chosen)])
            if not chosen:
                # Nothing here matches the task, but another upstream value does: an overview, only to a model that is KNOWN
                # to be able to fetch the rest. Otherwise leaving anything out is a guess.
                if not (cfg.task_aware_compaction and elsewhere and recoverable):
                    raise Full(failure or "requirements_unverifiable")
                for doc in docs:
                    if doc.analysis.units:
                        doc.kept = requirements.merge([*relevance.digest(doc), *doc.fetched])  # as reported
                record.task_needs = [*record.task_needs, "overview_only"]
        record.relevance_judge = "semantic" if searched else "model" if chosen else "lexical"
        if record.relevance_judge == "model":  # a document too small for the model to judge is not cut on its word
            for doc in docs:
                if doc.version_id not in chosen:
                    doc.kept = [(0, len(doc.content))]
        record.contradictions = judge.conflicting_lines(docs, wanted)

        tool = model_retrieval  # a grant is for a model KNOWN to use it; a backend that retrieves does not make one capable
        fits_whole = spare is None or record.reduced_tokens <= spare
        incomplete = state.unsatisfied
        if record.task_confidence == "medium" and fits_whole:
            # the task is only moderately understood: omit only what can be recovered, and only when every requirement is verified
            if not recoverable:
                raise Full("task_confidence_medium_not_recoverable")
            if any(q["status"] != "sufficient" for q in state.requirements):
                raise Full("task_confidence_medium_completeness_uncertain")
        # with nothing to fetch the rest, an excerpt stands only if every requirement is verifiably inside it
        validated = (
            cfg.completeness_validation
            and state.checkable
            and not incomplete
            and bool(state.requirements)
            and all(q["status"] == "sufficient" and not q["missing"] for q in state.requirements)
        )
        safe = recoverable or validated
        if incomplete and cfg.full_output_fallback and fits_whole and (backend or not tool):
            raise Full("requirement_not_satisfied")
        if not recoverable and not validated:
            if fits_whole:
                raise Full("no_retrieval_path")
            incomplete = True  # cannot send the whole value: say plainly what is not here
        if not judge.omission_justified(cfg, bool(searched or chosen), safe):
            if fits_whole:
                raise Full(failure or "relevance_unverifiable")
            incomplete = True
        if not recoverable and fits_whole and self._not_located(wanted, state.requirements, others):
            raise Full("required_information_not_located")  # the agent cannot ask: let it read the whole original
        if incomplete and not tool and not fits_whole:
            record.fallback_reason = "context_budget_exceeded_incomplete"
        if not self._check_handoff(docs, record, fits_whole):
            incomplete = True
        plan = delivery.Plan({x.version_id: requirements.merge(x.kept) for x in docs}, tool, incomplete)
        return plan, searched is not False

    def _infer(
        self, cfg: ContextSettings, consumers: Sequence[ConsumerProfile], request: str, d: Dependency
    ) -> task_inference.AgentTaskContext:
        """One context for the agents of this delivery (parallel agents are delivered one by one, each with its own)."""
        return task_inference.combine(
            [
                task_inference.infer(
                    request,
                    c.instructions if cfg.task_inference else "",
                    agent_name=c.name,
                    dependency_keys=[d.key],
                    override=cfg.task_override,
                )
                for c in consumers
            ]
        )

    def _check_handoff(self, docs: Sequence[planner.Doc], record: Record, fits_whole: bool) -> bool:
        """The claims the delivered excerpt rests on (items of the stored handoff that are inside it) become an evidence-backed
        CompactHandoff and are validated against the originals; an unsupported claim is dropped (bounded repair, once) and
        what is left revalidated. Still invalid: the whole original goes. Returns whether the check passed."""
        sources = {x.version_id: x.content for x in docs}
        proposals = []
        for doc in docs:
            for category, items in (doc.handoff or {}).items():
                kind = _COMPACT_CATEGORY.get(category)
                for i in items if kind and isinstance(items, list) else ():
                    a, b = i["start"], i["end"]
                    if any(x <= a and b <= y for x, y in requirements.merge(doc.kept)):
                        quote = doc.content[a:b]
                        proposals.append(
                            {
                                "category": kind,
                                "claim": " ".join(quote.split()),
                                "quotes": [{"version": doc.version_id, "quote": quote, "start": a}],
                            }
                        )
        if not proposals:
            return True
        built = compact_handoff.build("", sources, proposals)
        result = handoff_validation.validate(built, sources, ())
        record.handoff_claims, record.handoff_rejected_claims = len(built.items), built.rejected_claims
        record.handoff_check = "valid"
        problems = [i for i in result.issues if i.check != "requirement"]
        if problems or built.rejected_claims:
            drop = set(handoff_validation.repair_candidates(result, built))
            built = replace(built, items=tuple(x for n, x in enumerate(built.items) if n not in drop))
            result = handoff_validation.validate(built, sources, ())
            problems = [i for i in result.issues if i.check != "requirement"]
            record.handoff_claims, record.handoff_check = len(built.items), "repaired"
        if problems:
            record.handoff_check = "invalid"
            if fits_whole:
                raise Full("handoff_validation_failed")
            return False
        return True

    def _chosen(self, doc: planner.Doc, chosen: Mapping[str, frozenset[int]]) -> list[tuple[int, int]]:
        return [(u.start, u.end) for u in doc.analysis.units if u.id in chosen.get(doc.version_id, ())]

    def _not_located(
        self, wanted: Sequence[requirements.Requirement], found: Sequence[Mapping[str, Any]], others: Sequence[str]
    ) -> bool:
        """A figure the task asks for that neither word nor meaning located here, and that no other input holds."""
        return any(
            requirements.wants_value(r)
            and not q["source_references"]
            and not q["missing"]
            and not any(requirements.matches(r, line) for text in others for line in text.splitlines())
            for r, q in zip(wanted, found, strict=True)
        )

    def _docs(self, d: Dependency) -> list[planner.Doc]:
        """The originals behind one value, with the text the value puts between them."""
        if len(d.sources) != len(d.outputs) or not d.sources:
            raise Full("original_unavailable")
        docs, position = [], 0
        for source in d.sources:
            found = d.text.find(source.content, position)
            if found < 0 or not source.content:
                raise Full("value_differs_from_original")
            docs.append(planner.Doc(source.version_id, source.content, heading=d.text[position:found].lstrip("\n")))
            position = found + len(source.content)
        if d.text[position:].strip():
            raise Full("value_differs_from_original")
        return docs

    async def _load_handoff(
        self, doc: planner.Doc, source: Any, record: Record, cfg: ContextSettings, consumers: Sequence[ConsumerProfile]
    ) -> None:
        """The stored contract when there is one, else built now; a model classifies only what structure and cues could not."""
        handoff = source.handoff
        if handoff is None:
            handoff = contract.build(doc.content, source_step_id=source.step_key, source_output_version=doc.version_id)
        problem = contract.invalid_reason(handoff, doc.content) if cfg.handoff_validation else None
        record.handoff_validation = "failed" if problem else "passed"
        if problem:
            raise Full(problem)
        unclassified = not any(handoff.get(c) for c in contract.CRITICAL) or contract.unreadable_language(doc.content)
        wanted = cfg.handoff_generation == "model" or (cfg.handoff_generation == "auto" and unclassified)
        if wanted and self._extractor is not None and handoff["metadata"]["method"] == "deterministic":
            handoff = await self._assist.classify(doc, handoff, record, consumers)
        elif contract.unreadable_language(doc.content) and self._extractor is None:
            raise Full("unclassifiable_language")
        doc.handoff = handoff
        record.handoff_method = handoff["metadata"]["method"]
        record.handoff_tokens += contract.tokens_of(handoff)

    def _across_dependencies(self, records: Mapping[int, Record]) -> None:
        """A requirement answered by one upstream value is not reported as missing from the others."""
        found = {q["requirement"] for r in records.values() for q in r.requirements if q["source_references"]}
        for r in records.values():
            r.requirements = [
                q for q in r.requirements if q["source_references"] or q["missing"] or q["requirement"] not in found
            ]

    def _grant(
        self,
        deps: list[Dependency],
        records: Mapping[int, Record],
        grants: Mapping[int, dict[str, Any]],
        cfg: ContextSettings,
        consumers: Sequence[ConsumerProfile],
        room: int,
    ) -> list[Dependency]:
        """Mark what the step may retrieve. Nothing is offered unless something was actually left out for a tool-capable
        agent."""
        if not grants:
            return deps
        saved = sum(records[i].original_tokens - records[i].final_tokens for i in grants)
        marked = list(deps)
        for i, record in records.items():
            d = deps[i]
            source = grants.get(i) or {
                "outputs": [{"output_version_id": o["output_version_id"], "content_hash": o["content_hash"]} for o in d.outputs],
                "complete": record.strategy not in EXCERPTS,
                "present": [],
            }
            marked[i] = replace(
                d,
                retrieval={
                    "key": d.key,
                    "source": source,
                    # never below one useful part, or what was omitted could not be recovered at all
                    "budget_tokens": max(room, cfg.compaction_min_tokens),
                    "max_calls": min(cfg.retrieval_max_calls, *(c.retrieval_calls for c in consumers)),
                    "max_tokens_per_call": cfg.retrieval_max_tokens_per_call,
                    "max_pages": cfg.retrieval_max_pages,
                    "saved_tokens": saved,
                    "missing_terms": [
                        r["requirement"] for x in records.values() for r in x.requirements if r["status"] == "missing"
                    ][:10],
                },
            )
        return marked

    def _report(self, step_key: str, records: Mapping[int, Record], budget: int | None, final_context: int) -> None:
        over = budget is not None and final_context > budget
        for record in records.values():
            data = {
                **asdict(record),
                "requirements": [r["status"] for r in record.requirements],  # no wording from the task or an output
                "contradictions": len(record.contradictions),
                "step_key": step_key,
                "final_context_tokens": final_context,
                "dependency_budget_tokens": budget,
                "budget_exceeded": over,
                "estimate_method": "ceil(characters / 4); compaction call tokens as `compaction_usage_source` says",
            }
            log.info("context_compaction", run_id=self._run, **data)
            span = self._trace.child("context:compaction", "span", metadata=data)
            span.update(level="WARNING" if over or record.handoff_validation == "failed" else None)
            span.end()
        if over:
            log.warning("context_budget_exceeded_by_inputs", run_id=self._run, step_key=step_key, tokens=final_context)
