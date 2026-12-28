"""The completeness state of one downstream execution, and the check of its reply (pure, no model call).

Nothing is marked verified unless it could be shown: every checked requirement was sufficient and every number in the reply
is found in what the step was given.
"""

from collections.abc import Mapping, Sequence
from dataclasses import asdict
from typing import Any

import structlog

from nexus.maf.context.engine import Dependency
from nexus.maf.context.model_assist import plain_record
from nexus.maf.context.requirements import unsupported_values

log = structlog.get_logger()
STATE_PREFIX = "__context__."
_UNVERIFIABLE_SOURCE = ("original_unavailable", "value_differs_from_original")
# a retrieval the agent asked for and did not get
_UNRECOVERED = ("not_found", "unavailable", "denied", "error", "limit", "budget", "page_limit")


def completeness_of(r: Mapping[str, Any]) -> str:
    """How complete ONE delivered dependency is: complete_input | sufficient | partially_sufficient | missing | unverified |
    incomplete."""
    if r["unavailable"] or r["incomplete"]:
        return "incomplete"
    if r["strategy"] in ("full", "lossless"):
        return "unverified" if r["fallback_reason"] in _UNVERIFIABLE_SOURCE else "complete_input"
    statuses = {q["status"] for q in r["requirements"]}
    for level in ("partially_sufficient", "missing", "sufficient"):
        if level in statuses:
            return level
    return "unverified"


def context_state_key(step_key: str) -> str:
    return f"{STATE_PREFIX}{step_key}"


def summarise(dependencies: Sequence[Dependency], step_key: str = "", agent_ids: Sequence[str] = ()) -> dict[str, Any] | None:
    """JSON-safe, so MAF checkpoints it. Only identifiers, ranges, statuses and sizes; no output text beyond requirement and
    label wording. Every dependency is listed, however it was delivered."""
    if not dependencies:
        return None
    reports = []
    for d in dependencies:
        if d.report is None:  # no compactor: passed as written
            record = asdict(plain_record(d, step_key, agent_ids, "full", "not_compacted"))
            reports.append({**record, "completeness": completeness_of(record)})
        else:
            reports.append(d.report)
    fields = (
        "read_key", "strategy", "fallback_reason", "original_tokens", "final_tokens", "handoff_method", "handoff_validation",
        "retrieved_tokens", "retrieval_calls", "net_savings_tokens", "requirements", "contradictions",
        "source_output_version_ids", "output_hashes",
        "delivery_mode", "task_needs", "original_chars", "delivered_chars",
        "retained_original_tokens", "excerpt_overhead_tokens", "retention_ratio", "proposed_retention_ratio",
        "omitted_sections", "relevance_judge", "completeness", "consumer_agent_ids",
    )  # fmt: skip
    optional = (
        "retained_original_tokens",
        "excerpt_overhead_tokens",
        "retention_ratio",
        "proposed_retention_ratio",
        "task_confidence",
        "task_inference_method",
        "handoff_check",
        "shadow",  # shadow mode: what would have been delivered (estimates, no output text)
    )  # absent from reports made before them
    kept = [{k: (r.get(k) if k in optional else r[k]) for k in fields} for r in reports]
    levels = [r["completeness"] for r in kept]
    if all(x == "complete_input" for x in levels):
        completeness = "complete_input"  # the whole originals were sent
    else:
        order = ("incomplete", "partially_sufficient", "missing", "unverified", "sufficient")
        completeness = next(x for x in order if x in levels)
    return {"completeness": completeness, "estimated_tokens": True, "dependencies": kept}


def after_run(report: Mapping[str, Any], calls: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The report with what the model retrieved itself. Something it asked for and did not get makes the context incomplete."""
    unrecovered = [c["status"] for c in calls if c["status"] in _UNRECOVERED]
    activity = {
        "calls": len(calls),
        "retrieved_tokens": sum(c["retrieved_tokens"] for c in calls),
        "statuses": [c["status"] for c in calls],
        "unrecovered": len(unrecovered),
    }
    return {**report, "model_retrieval": activity, "completeness": "incomplete" if unrecovered else report["completeness"]}


def log_step(event: str, step_key: str, report: Mapping[str, Any]) -> None:
    """One line per downstream step: modes, sizes, omissions, retrieval, fallbacks and completeness (no task wording)."""
    shown = publishable(report)
    keys = (
        "read_key", "consumer_agent_ids", "delivery_mode", "strategy", "original_tokens", "final_tokens", "omitted_sections",
        "retrieved_tokens", "retrieval_calls", "fallback_reason", "completeness",
    )  # fmt: skip
    log.info(
        event,
        step_key=step_key,
        completeness=shown["completeness"],
        model_retrieval=shown.get("model_retrieval"),
        dependencies=[{k: d[k] for k in keys} for d in shown["dependencies"]],
    )


def publishable(report: Mapping[str, Any]) -> dict[str, Any]:
    """The report for run events, logs and traces: no wording from the task (agent instructions) or from an output."""
    return {
        **report,
        "dependencies": [
            {
                **d,
                "requirements": [{k: v for k, v in q.items() if k != "requirement"} for q in d["requirements"]],
                "contradictions": len(d["contradictions"]),
            }
            for d in report["dependencies"]
        ],
    }


def check_answer(report: Mapping[str, Any], answer: str, sources: Sequence[str]) -> dict[str, Any]:
    unsupported = unsupported_values(answer, sources)
    conflicts = [c for d in report["dependencies"] for c in d["contradictions"]]
    verified = report["completeness"] in ("complete_input", "sufficient") and not unsupported and not conflicts
    return {
        **report,
        "answer_check": {
            "status": "verified" if verified else "unverified",
            "completeness": report["completeness"],
            "unsupported_values": unsupported,
            "contradictions": conflicts,
        },
    }
