"""A task-specific, evidence-backed compact representation of one or more immutable agent outputs (pure, no model call).

A generator (a model, or anything else) only PROPOSES items: a claim and the verbatim passages of the original it rests on. This
module resolves every passage against the original itself (version, offsets, hash); the generator's own offsets and quotes are
never trusted. A claim whose passage cannot be found in the original is rejected and recorded, never delivered as verified.
Validation of the result lives in `handoff_validation`.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from nexus.maf.context.handoff import content_hash

SCHEMA_VERSION = 1
CATEGORIES = ("key_findings", "decisions", "constraints", "assumptions", "risks", "unresolved_questions")
CONFIDENCE = ("high", "medium", "low", "unverified")


@dataclass(frozen=True)
class EvidenceReference:
    output_version_id: str
    section_id: str | None
    start: int
    end: int
    source_quote: str
    content_hash: str  # of the whole original the range points into


@dataclass(frozen=True)
class HandoffItem:
    category: str
    claim: str
    supporting_evidence: tuple[EvidenceReference, ...]
    confidence: str = "unverified"
    limitations: tuple[str, ...] = ()


@dataclass(frozen=True)
class CompactHandoff:
    task: str
    items: tuple[HandoffItem, ...]
    missing_requirements: tuple[str, ...]
    source_versions: tuple[str, ...]
    validation_status: str = "unvalidated"  # unvalidated | valid | invalid
    rejected_claims: int = 0  # proposals dropped because no evidence could be located
    schema_version: int = SCHEMA_VERSION
    generator: str = ""  # model or method identity, for cache keys and audit
    generation_tokens: Mapping[str, int] = field(default_factory=dict)

    def by_category(self, category: str) -> list[HandoffItem]:
        return [i for i in self.items if i.category == category]


def locate(content: str, quote: str, hint: int | None = None) -> tuple[int, int] | None:
    """Offsets of `quote` in `content`: exact match only (nearest to `hint` when it occurs more than once)."""
    if not quote or not quote.strip():
        return None
    found, at = [], content.find(quote)
    while at >= 0:
        found.append(at)
        at = content.find(quote, at + 1)
    if not found:
        return None
    start = min(found, key=lambda a: abs(a - hint)) if hint is not None else found[0]
    return start, start + len(quote)


def _section_of(content: str, start: int) -> str | None:
    heading = None
    offset = 0
    for line in content.splitlines(keepends=True):
        if offset > start:
            break
        if line.lstrip().startswith("#"):
            heading = line.strip().lstrip("#").strip() or None
        offset += len(line)
    return heading


def build(
    task: str,
    sources: Mapping[str, str],
    proposals: Sequence[Mapping[str, Any]],
    missing_requirements: Sequence[str] = (),
    *,
    generator: str = "",
    generation_tokens: Mapping[str, int] | None = None,
) -> CompactHandoff:
    """`sources`: version id -> original content. A proposal: {category, claim, quotes: [{version, quote, start?}], confidence?,
    limitations?}. Duplicate claims over the same evidence are merged."""
    items: list[HandoffItem] = []
    seen: set[tuple[str, tuple[tuple[str, int, int], ...]]] = set()
    rejected = 0
    for p in proposals:
        category, claim = str(p.get("category", "")), " ".join(str(p.get("claim", "")).split())
        refs: list[EvidenceReference] = []
        for q in p.get("quotes") or []:
            version = str(q.get("version", ""))
            content = sources.get(version)
            span = None if content is None else locate(content, str(q.get("quote", "")), q.get("start"))
            if content is not None and span is not None:
                refs.append(
                    EvidenceReference(
                        version,
                        _section_of(content, span[0]),
                        span[0],
                        span[1],
                        content[span[0] : span[1]],
                        content_hash(content),
                    )
                )
        if category not in CATEGORIES or not claim or not refs:
            rejected += 1  # no category, no claim, or nothing in the original backs it: not delivered as a finding
            continue
        marker = (claim.casefold(), tuple(sorted((r.output_version_id, r.start, r.end) for r in refs)))
        if marker in seen:
            continue
        seen.add(marker)
        confidence = str(p.get("confidence", "unverified"))
        items.append(
            HandoffItem(
                category, claim, tuple(refs), confidence if confidence in CONFIDENCE else "unverified",
                tuple(str(x) for x in p.get("limitations") or []),
            )
        )  # fmt: skip
    return CompactHandoff(
        task, tuple(items), tuple(missing_requirements), tuple(sources), rejected_claims=rejected, generator=generator,
        generation_tokens=dict(generation_tokens or {}),
    )  # fmt: skip


def fingerprint(handoff: CompactHandoff, requirement_fingerprint: str, policy_version: str) -> str:
    """Deterministic cache identity: source versions and hashes, the task requirements, schema, generator and validation policy.
    A cached handoff is reusable only while every one of them is unchanged."""
    hashes = sorted({(e.output_version_id, e.content_hash) for i in handoff.items for e in i.supporting_evidence})
    raw = json.dumps(
        [handoff.schema_version, handoff.source_versions, hashes, requirement_fingerprint, handoff.generator, policy_version],
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def render(handoff: CompactHandoff) -> str:
    """The text a receiving agent reads: claims grouped by kind, each with the offsets of its evidence, so any of it can be
    fetched from the original (`retrieve_agent_output`) and checked."""
    lines = [
        f"Task-specific summary of earlier output (validation: {handoff.validation_status}). Every claim cites the original."
    ]
    for category in CATEGORIES:
        group = handoff.by_category(category)
        if not group:
            continue
        lines.append(f"\n## {category.replace('_', ' ')}")
        for i in group:
            refs = ", ".join(f"{e.output_version_id}[{e.start}:{e.end}]" for e in i.supporting_evidence)
            note = f" Limits: {'; '.join(i.limitations)}." if i.limitations else ""
            lines.append(f"- {i.claim} ({i.confidence}; source {refs}).{note}")
    if handoff.missing_requirements:
        lines.append("\n## not established by the earlier output (do not guess)")
        lines += [f"- {m}" for m in handoff.missing_requirements]
    return "\n".join(lines)


def as_dict(handoff: CompactHandoff) -> dict[str, Any]:
    return asdict(handoff)
