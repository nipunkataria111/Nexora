"""Auto mode: picks the workflow of a project that fits a request. It only PICKS; the run is submitted like any other
(`run_service.submit`), which checks everything again.

Two steps, so that no database connection or row lock is held while the model answers:
  * `prepare`  reads the workflows this caller could run now, and the models that may be asked
  * `decide`   asks the model

The model is not configured separately and none is named here: it is one the candidate workflows' own agents already run on
(the most used one first), so Auto mode works in every project whose workflows can run. If it fails, the next one is asked.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import config_service, project_guard, workflow_access
from nexus.core.errors import DomainError, NotFoundError
from nexus.domain.config_resolution import ConfigResolutionError, ResolvedConfig
from nexus.domain.workflow_routing import INSTRUCTIONS, Candidate, UnreadableChoiceError, build_prompt, parse_choice
from nexus.domain.workflows import agent_ids_of

log = structlog.get_logger()

MATCHED = "matched"
NO_MATCH = "no_match"
NO_WORKFLOWS = "no_workflows"


class RoutingUnavailableError(DomainError):
    """No model could say which workflow fits. Choosing a workflow by hand still works."""

    code = "routing.unavailable"
    status_hint = 503


@dataclass(frozen=True)
class ModelReply:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None


class RouterModelError(Exception):
    """The model call failed; `code` is a stable, scrubbed code (never provider text)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class RouterModel(Protocol):
    """One question to one model. Implemented with Microsoft Agent Framework in `nexus.maf.workflow_router`."""

    async def complete(self, config: ResolvedConfig, *, project_id: UUID, instructions: str, prompt: str) -> ModelReply: ...


@dataclass(frozen=True)
class Prepared:
    project_id: UUID
    candidates: tuple[Candidate, ...]
    models: tuple[ResolvedConfig, ...]  # in the order to try them


@dataclass(frozen=True)
class RoutingResult:
    outcome: str  # MATCHED | NO_MATCH | NO_WORKFLOWS
    reason: str = ""
    workflow_id: str | None = None
    workflow_name: str | None = None
    model_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


async def _runnable_workflows(conn: AsyncConnection, project_id: UUID, viewer: UUID | None) -> list[dict[str, Any]]:
    """Active, published workflows this viewer may see, with the published definition: what a run would execute."""
    stmt = text(f"""select w.id, w.name, w.description, v.definition
        from workflows w join workflow_versions v on v.id = w.published_version_id
        where w.project_id = :p and w.deleted_at is null and w.status = 'active' and {workflow_access.visible_sql("w")}
        order by w.created_at, w.id""")  # noqa: S608
    return [dict(r) for r in (await conn.execute(stmt, {"p": project_id, "viewer": viewer})).mappings().all()]


async def _active_agents(conn: AsyncConnection, project_id: UUID) -> dict[str, str]:
    rows = await conn.execute(
        text("select id, name, description from agents where project_id = :p and deleted_at is null and status = 'active'"),
        {"p": project_id},
    )
    return {str(r[0]): f"{r[1]}: {r[2]}" if r[2] else r[1] for r in rows.all()}


async def _models_of(conn: AsyncConnection, project_id: UUID, uses: Counter[str]) -> tuple[ResolvedConfig, ...]:
    """One resolved configuration per distinct model among these agents, most used first (ties: first seen)."""
    by_model: dict[tuple[str, str], ResolvedConfig] = {}
    weight: Counter[tuple[str, str]] = Counter()
    for agent_id, count in uses.items():
        try:
            resolved = await config_service.resolve_agent_config(conn, project_id, UUID(agent_id))
        except (ConfigResolutionError, NotFoundError):
            continue  # a run of its workflow would report this; it just cannot be the router
        key = (resolved.llm_configuration_id, resolved.model_id)
        by_model.setdefault(key, resolved)
        weight[key] += count
    return tuple(by_model[key] for key, _ in weight.most_common())


async def _in_phase(
    conn: AsyncConnection, project_id: UUID, workflows: list[dict[str, Any]], phase_id: UUID | None
) -> list[dict[str, Any]]:
    """With `phase_id`, only that phase's workflows; without it, every workflow."""
    if phase_id is None:
        return workflows
    rows = await conn.execute(
        text("select workflow_id from project_phase_workflows where project_id = :p and phase_id = :i"),
        {"p": project_id, "i": phase_id},
    )
    inside = {str(r[0]) for r in rows.all()}
    return [w for w in workflows if str(w["id"]) in inside]


async def prepare(conn: AsyncConnection, *, project_id: UUID, viewer: UUID | None, phase_id: UUID | None = None) -> Prepared:
    await project_guard.assert_writable(conn, project_id, project_guard.EXECUTE)  # no model call for a project that cannot run
    workflows = await _in_phase(conn, project_id, await _runnable_workflows(conn, project_id, viewer), phase_id)
    agents = await _active_agents(conn, project_id)
    candidates: list[Candidate] = []
    uses: Counter[str] = Counter()
    for workflow in workflows:
        ids = agent_ids_of(workflow["definition"])
        if any(a not in agents for a in ids):  # submitting it would be refused, so it is not offered to the router
            log.info("workflow_routing_candidate_skipped", workflow_id=str(workflow["id"]), reason="agent_not_active")
            continue
        uses.update(ids)
        candidates.append(
            Candidate(str(workflow["id"]), workflow["name"], workflow["description"], tuple(agents[a] for a in ids))
        )
    return Prepared(project_id, tuple(candidates), await _models_of(conn, project_id, uses))


async def decide(
    router: RouterModel,
    prepared: Prepared,
    *,
    request: str,
    attachment_names: Sequence[str],
    previous_workflow_id: UUID | None,
) -> RoutingResult:
    candidates = prepared.candidates
    if not candidates:
        return RoutingResult(NO_WORKFLOWS)
    prompt = build_prompt(candidates, request, attachment_names, str(previous_workflow_id) if previous_workflow_id else None)
    failures: list[str] = []
    for config in prepared.models:
        try:
            reply = await router.complete(config, project_id=prepared.project_id, instructions=INSTRUCTIONS, prompt=prompt)
            choice = parse_choice(reply.text, len(candidates))
        except RouterModelError as error:
            failures.append(error.code)
            log.warning("workflow_routing_model_failed", model=config.model_id, code=error.code)
            continue
        except UnreadableChoiceError:
            failures.append("routing.unreadable_reply")
            log.warning("workflow_routing_model_failed", model=config.model_id, code="routing.unreadable_reply")
            continue
        chosen = None if choice.index is None else candidates[choice.index]
        return RoutingResult(
            MATCHED if chosen else NO_MATCH,
            reason=choice.reason,
            workflow_id=chosen.workflow_id if chosen else None,
            workflow_name=chosen.name if chosen else None,
            model_id=config.model_id,
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
        )
    codes = ", ".join(sorted(set(failures))) or "no model is configured for the project's workflows"
    raise RoutingUnavailableError(f"Auto mode could not choose a workflow ({codes}). Choose one yourself.")
