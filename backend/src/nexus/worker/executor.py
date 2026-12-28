"""Executes one run: claim-independent. Builds everything from the run's immutable snapshot, runs the compiled workflow under
supervision (heartbeat + cancel), and finalises exactly once. Only failure CODES are stored; internal errors are
logged by type."""

import asyncio
import contextlib
import json
import time
from collections.abc import Callable, Iterable
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from nexus.application import (
    audit_service,
    human_request_service,
    mcp_runtime,
    mcp_store,
    model_discovery_service,
    run_service,
    run_summary_service,
    usage_service,
)
from nexus.application.mcp_oauth import EntraAccessTokens
from nexus.application.mcp_runtime import McpToolExecutor
from nexus.application.ports import McpGateway, SecretStore
from nexus.application.tool_executor import RestToolExecutor
from nexus.application.tracing import NOOP_TRACER, Tracer
from nexus.core.config import Settings
from nexus.core.errors import DomainError, NotFoundError
from nexus.domain.budgets import Limits
from nexus.domain.config_resolution import ConfigResolutionError
from nexus.domain.context_settings import ContextConfig, ContextSettings
from nexus.domain.hitl import (
    ASK_HUMAN_NAME,
    ask_human_problems,
    auto_approves,
    is_question_list,
    read_agent_questions,
    redact_arguments,
    step_answer,
)
from nexus.domain.runs import FAILURE_MESSAGES
from nexus.infrastructure.auth.entra_oauth import entra_client_from_settings
from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.secrets.crypto import cipher_from_settings
from nexus.maf.agents import AgentFactory, AgentSpec, RunScope, keep_waiting_tools
from nexus.maf.checkpoint_keys import CheckpointContext, CheckpointKeyUnavailableError, load_checkpoint_keyring
from nexus.maf.checkpoints import PostgresCheckpointStorage
from nexus.maf.context.boundary import ContextBoundary
from nexus.maf.context.compaction import OutputCompactor
from nexus.maf.context.embeddings import build_embedder
from nexus.maf.context.engine import ContextEngine
from nexus.maf.context.extractor import build_extractor
from nexus.maf.context.policy import CompactionPolicy, consumer_profiles
from nexus.maf.context.provider import TOOL_NAME as RETRIEVAL_TOOL_NAME
from nexus.maf.context.retrieval import RetrievalPolicy, RetrievalService
from nexus.maf.context.semantic import semantic_search
from nexus.maf.context.store import RunOutputStore
from nexus.maf.middleware import RunFailureState
from nexus.maf.observability import RunObserver
from nexus.maf.orchestrations import (
    Orchestration,
    compile_orchestration,
    input_messages,
    orchestration_step,
    request_origin,
    run_orchestration,
)
from nexus.maf.prompt_metrics import CHARS_PER_TOKEN
from nexus.maf.run_summary import RunSummarizer
from nexus.maf.runtime import RunRuntime, load_specs_from_snapshot
from nexus.maf.tools import RunToolContext, ToolGate, qualify_call_id
from nexus.maf.workflow import (
    CHECKPOINT_TYPES,
    HumanQuestion,
    RunInput,
    RunTerminatedError,
    compile_workflow,
    guard_loops,
    passes_from_state,
    workflow_name,
)
from nexus.worker import queue as q

log = structlog.get_logger()
CANCELLED = "run.cancelled"


class ClientProvider(Protocol):
    """Resolves provider clients for a run's agents (async, up front) and returns a sync lookup for AgentFactory."""

    async def prepare(self, specs: Iterable[AgentSpec], state: RunFailureState) -> Callable[[AgentSpec], Any]: ...


class AwaitingHumanError(Exception):
    """The workflow is paused on human decisions. Not a failure: the run waits with no task, lease or memory held."""

    def __init__(self, pending: int) -> None:
        super().__init__("awaiting human decision")
        self.pending = pending


class LeaseLostError(Exception):
    """Another worker owns the job now; stop touching the run."""


class JobDeferredError(Exception):
    """This worker handed the job back to the queue for another attempt."""


def _tools_awaiting_approval(checkpoint: Any) -> set[str]:
    return {
        event.data.function_call.name
        for event in checkpoint.pending_request_info_events.values()
        if getattr(event.data, "type", None) == "function_approval_request"
    }


class RunExecutor:
    def __init__(
        self,
        engine: AsyncEngine,
        settings: Settings,
        secrets: SecretStore,
        egress: EgressPolicy,
        clients: ClientProvider | None,
        owner: str,
        tracer: Tracer = NOOP_TRACER,
        mcp: McpGateway | None = None,  # None: MCP tool calls are refused
    ) -> None:
        self._tracer, self._mcp = tracer, mcp
        self._summarizer: RunSummarizer | None = None
        self._cipher = cipher_from_settings(settings)  # tool secrets are decrypted from the database
        # Microsoft sign-ins of MCP integrations: one per process, it keeps access tokens in memory until shortly before expiry
        entra_client = entra_client_from_settings(settings)
        self._entra_tokens = None if entra_client is None else EntraAccessTokens(engine, self._cipher, entra_client)
        self._e, self._s, self._secrets, self._egress, self._clients, self.owner = (
            engine,
            settings,
            secrets,
            egress,
            clients,
            owner,
        )

    # -- entry --------------------------------------------------------------------------------------------------------------
    async def execute(self, job: q.Job) -> None:
        run = await self._begin(job)
        if run is None:
            return
        state = RunFailureState()
        t0 = time.monotonic()
        with self._tracer.run_trace(**await self._trace_args(run)) as root:
            observer = RunObserver(
                self._e,
                run["id"],
                run["project_id"],
                run["workflow_id"],
                run["attempt"],
                state,
                tracer=self._tracer,
                root=root,
            )
            outcome: tuple[str, str | None] = ("failed", "run.internal_error")
            try:
                output = await self._run(run, job, state, observer)
            except LeaseLostError:
                outcome = ("lease_lost", None)
                raise
            except AwaitingHumanError as e:
                outcome = ("awaiting_human", None)
                await self._finalize_waiting(run, e.pending, job)
            except RunTerminatedError as e:
                outcome = ("cancelled" if e.failure_code == CANCELLED else "failed", e.failure_code)
                await self._finalize_failure(run, job, e.failure_code, e.detail)
            except asyncio.CancelledError:
                outcome = ("interrupted", "worker.shutdown")
                raise  # worker shutdown: leave the run for re-delivery
            except CheckpointKeyUnavailableError as e:
                if await self._defer(run, job, e.code):
                    outcome = ("deferred", e.code)
                    raise JobDeferredError from None
                outcome = ("failed", e.code)
                await self._finalize_failure(run, job, e.code)
            except (ConfigResolutionError, NotFoundError):
                outcome = ("failed", "config.invalid")
                await self._finalize_failure(run, job, "config.invalid")
            except DomainError as e:
                outcome = ("failed", e.code)
                await self._finalize_failure(run, job, e.code)
            except Exception as e:  # noqa: BLE001 - boundary: never leak internals into the run record
                log.error("run_failed_unexpectedly", run_id=str(run["id"]), error_type=type(e).__name__, code=state.code)
                outcome = ("failed", state.code or "run.internal_error")  # e.g. llm.rate_limited set by the transport
                await self._finalize_failure(run, job, outcome[1] or "run.internal_error")
            else:
                outcome = ("completed", None)
                await self._finalize_success(run, job, output)
            finally:
                log.info("run_attempt_ended", outcome=outcome[0], code=outcome[1], **self._job_fields(run, job))
                await self._log_context_totals(root, run)
                await self._close_trace(root, run, observer, outcome, t0)

    async def summarize(self, job: q.Job) -> None:
        """The `run.summarize` job: writes the summary of a run that has ended. Never changes the run (see RunSummarizer)."""
        if self._summarizer is None:
            self._summarizer = RunSummarizer(self._e, self._s, self._clients, self._tracer, self._trace_args)
        await self._summarizer.summarize(job)

    def _job_fields(self, run: dict[str, Any], job: q.Job) -> dict[str, Any]:
        return {
            "worker_id": self.owner,
            "job_id": str(job.id),
            "job_attempt": job.attempts,
            "run_id": str(run["id"]),
            "project_id": str(run["project_id"]),
            "workflow_id": str(run["workflow_id"]),
            "user_id": str(run["initiated_by"]),
        }

    # -- observability ------------------------------------------------------------------------------------------------------
    async def _trace_args(self, run: dict[str, Any]) -> dict[str, Any]:
        name = "workflow-run"
        if self._tracer.enabled:
            try:
                async with self._e.connect() as c:
                    wf = (
                        await c.execute(
                            text("select name from workflows where id = :w and project_id = :p"),
                            {"w": run["workflow_id"], "p": run["project_id"]},
                        )
                    ).scalar()
                name = f"workflow:{wf}" if wf else name
            except Exception as e:  # noqa: BLE001 - a missing name never stops a run
                log.warning("trace_name_unavailable", run_id=str(run["id"]), error_type=type(e).__name__)
        snap = run["config_snapshot"] or {}
        return {
            "run_id": str(run["id"]),
            "name": name,
            "metadata": {
                "workflow_id": str(run["workflow_id"]),
                "workflow_version": (snap.get("workflow") or {}).get("version"),
                "workflow_run_id": str(run["id"]),
                "project_id": str(run["project_id"]),
                "run_attempt": run["attempt"],
                "environment": self._s.environment,
            },
            "user_id": str(run["initiated_by"]) if self._s.langfuse_capture_user_id else None,
            "tags": ["workflow-run", f"project:{run['project_id']}"],
        }

    async def _log_context_totals(self, root: Any, run: dict[str, Any]) -> None:
        try:
            async with self._e.connect() as c:
                totals = await usage_service.context_totals(c, run["id"])
        except Exception as e:  # noqa: BLE001 - measurement never changes a run's outcome
            log.warning("context_totals_unavailable", run_id=str(run["id"]), error_type=type(e).__name__)
            return
        log.info("context_run_summary", run_id=str(run["id"]), **totals)
        root.event("context.run_summary", metadata=totals)

    async def _close_trace(
        self, root: Any, run: dict[str, Any], observer: RunObserver, outcome: tuple[str, str | None], t0: float
    ) -> None:
        """Attempt summary + run totals so far (ALL attempts, from the usage table: the authoritative, de-duplicated sum)."""
        if not self._tracer.enabled:
            return
        status, code = outcome
        totals: dict[str, Any] = {}
        try:
            async with self._e.connect() as c:
                u = await usage_service.run_usage(c, run["project_id"], run["id"])
            totals = {
                "run_usage_all_attempts": u["usage"],
                "run_cost_all_attempts": u["cost"],
                "agents_executed": u["agentsExecuted"],
            }
            timing = {"start_time": u["startedAt"], "end_time": u["finishedAt"], "total_duration_seconds": u["durationSeconds"]}
        except Exception as e:  # noqa: BLE001
            log.warning("trace_totals_unavailable", run_id=str(run["id"]), error_type=type(e).__name__)
            timing = {}
        root.update(
            metadata={
                "workflow_status": status,
                "failure_code": code,
                "attempt_duration_ms": int((time.monotonic() - t0) * 1000),
                "attempt_usage": observer.totals.as_dict(),
                "attempt_prompt_components": observer.components.as_dict(),
                **timing,
            },
            output={"status": status, "failure_code": code, **totals},
            level="ERROR"
            if status == "failed"
            else ("WARNING" if status in ("cancelled", "interrupted", "lease_lost") else None),
            status_message=code,
        )
        if status == "awaiting_human":
            root.event("hitl.paused", metadata={"workflow_run_id": str(run["id"])})

    async def _trace_decisions(self, root: Any, run_id: UUID, request_ids: Iterable[str]) -> None:
        """HITL decisions that let this attempt resume: what was decided and how long it waited. Never the answer text."""
        if not self._tracer.enabled:
            return
        ids = list(request_ids)
        if not ids:
            return
        try:
            async with self._e.connect() as c:
                rows = (
                    await c.execute(
                        text(
                            "select kind, status, tool_name, step_key, decided_via, "
                            "extract(epoch from (coalesce(decided_at, now()) - requested_at)) as waited "
                            "from human_requests where run_id = :r and (maf_request_id = any(:m) "
                            "or (kind = 'input' and arguments->>'batchOf' = any(:m)))"
                        ),
                        {"r": run_id, "m": ids},
                    )
                ).all()
        except Exception as e:  # noqa: BLE001
            log.warning("trace_hitl_unavailable", run_id=str(run_id), error_type=type(e).__name__)
            return
        names = {
            "approved": "hitl.approval_received",
            "rejected": "hitl.approval_rejected",
            "provided": "hitl.input_received",
            "expired": "hitl.request_expired",
        }
        for r in rows:
            root.event(
                names.get(r.status, f"hitl.{r.status}"),
                metadata={
                    "kind": r.kind,
                    "status": r.status,
                    "tool_name": r.tool_name,
                    "step_key": r.step_key,
                    "decided_via": r.decided_via,
                    "waiting_seconds": float(r.waited) if r.waited is not None else None,
                },
            )
        root.event("hitl.resumed", metadata={"decisions": len(rows)})

    # -- state transitions --------------------------------------------------------------------------------------------------
    async def _begin(self, job: q.Job) -> dict[str, Any] | None:
        async with self._e.begin() as c:
            r = (
                (
                    await c.execute(
                        text(
                            "select id, project_id, workflow_id, workflow_version_id, status, instruction, inputs, budget, "
                            "config_snapshot, approval_policy, cancel_requested_at, started_at, attempt, initiated_by "
                            "from runs where id = :i for update"
                        ),
                        {"i": job.run_id},
                    )
                )
                .mappings()
                .first()
            )
            if r is None or r["status"] in ("cancelled", "completed", "failed", "interrupted"):
                return None
            recorded = {
                "runId": r["id"],
                "projectId": r["project_id"],
                "workflowId": r["workflow_id"],
                "userId": r["initiated_by"],
            }
            if any(k in job.payload and job.payload[k] != str(v) for k, v in recorded.items()):  # older jobs carry less
                log.error("job_context_mismatch", **self._job_fields(dict(r), job))
                await self._finish_row(
                    c, r["id"], r["project_id"], "failed", "job.context_mismatch", "run.failed", {"code": "job.context_mismatch"}
                )
                return None
            if r["status"] in ("cancelling",) or r["cancel_requested_at"] is not None:
                await self._finish_row(c, r["id"], r["project_id"], "cancelled", None, "run.cancelled", {})
                return None
            if r["status"] not in ("queued", "running"):
                return None  # awaiting_* runs are resumed when the last decision queues a new job
            if (
                r["status"] == "running"
                and (
                    await c.execute(
                        text(
                            "select 1 from background_jobs where run_id = :r and id <> :j and status = 'running' "
                            "and lease_expires_at >= now()"
                        ),
                        {"r": r["id"], "j": job.id},
                    )
                ).first()
            ):
                log.warning("duplicate_job_skipped", **self._job_fields(dict(r), job))
                return None
            pstatus = (
                await c.execute(text("select status from projects where id = :p for share"), {"p": r["project_id"]})
            ).scalar()
            if pstatus != "active":  # N-27: no workflow execution (start or resume) in an inactive/archived project
                await self._finish_row(
                    c, r["id"], r["project_id"], "failed", "project.not_active", "run.failed", {"code": "project.not_active"}
                )
                return None
            if await self._stop_after_interrupted_call(c, r["id"], r["project_id"]):
                return None
            resumed = (
                await c.execute(text("select count(*) from run_checkpoints where run_id = :i"), {"i": r["id"]})
            ).scalar_one() > 0
            await c.execute(
                text(
                    "update runs set status = 'running', started_at = coalesce(started_at, now()), attempt = attempt + 1, "
                    "lease_owner = :o, row_version = row_version + 1 where id = :i"
                ),
                {"i": r["id"], "o": self.owner},
            )
            await run_service.append_event(
                c, r["id"], r["project_id"], "run.resumed" if resumed else "run.started", {"attempt": job.attempts}
            )
            log.info("run_attempt_started", resumed=resumed, **self._job_fields(dict(r), job))
            return {**dict(r), "attempt": r["attempt"] + 1}  # the value just written

    async def _stop_after_interrupted_call(self, c: AsyncConnection, run_id: UUID, project_id: UUID) -> bool:
        """An earlier attempt ended during an MCP call that is not safe to repeat: the run stops instead of continuing, so
        that nothing asks for the same operation again without a person deciding to."""
        calls = await mcp_runtime.settle_interrupted_calls(c, run_id)
        unrepeatable = [call for call in calls if not call.repeatable]
        for call in unrepeatable:
            await run_service.append_event(
                c,
                run_id,
                project_id,
                "tool.failed",
                {
                    "tool": call.tool_name,
                    "toolId": str(call.tool_id),
                    "toolCallId": call.call_id,
                    "error": mcp_runtime.OUTCOME_UNKNOWN,
                    "outcome": "outcome_unknown",
                },
                step_key=call.step_key,
                agent_id=call.agent_id,
            )
        if not unrepeatable:
            return False
        await self._finish_row(c, run_id, project_id, "failed", mcp_runtime.OUTCOME_UNKNOWN, "run.failed", {})
        return True

    def _fence(self, job: q.Job | None) -> tuple[str, dict[str, Any]]:
        """A worker that lost its job must not change the run: the new owner decides."""
        if job is None:
            return "", {}
        return (
            " and lease_owner = :o and exists (select 1 from background_jobs j where j.id = :j and j.lease_owner = :o "
            "and j.status = 'running')",
            {"o": self.owner, "j": job.id},
        )

    async def _finish_row(
        self,
        c: AsyncConnection,
        run_id: UUID,
        project_id: UUID,
        status: str,
        code: str | None,
        event: str,
        data: dict[str, Any],
        job: q.Job | None = None,
    ) -> bool:
        fence, owner = self._fence(job)
        row = (
            await c.execute(
                text(
                    "update runs set status = :s, failure_code = :c, finished_at = now(), lease_owner = null, "  # noqa: S608 - fixed fragments, bound values
                    "row_version = row_version + 1 where id = :i and status in ('queued', 'running', 'cancelling')"
                    + fence
                    + " returning 1"
                ),
                {"s": status, "c": code, "i": run_id, **owner},
            )
        ).first()
        if row is None:
            return False
        charged = (
            await c.execute(
                text("""update budget_usage set tokens = tokens + reserved_tokens, cost = cost + reserved_cost,
                turns = turns + reserved_turns, tool_calls = tool_calls + reserved_tool_calls, reserved_tokens = 0,
                reserved_cost = 0,
                reserved_turns = 0, reserved_tool_calls = 0 where run_id = :i and (reserved_tokens > 0 or reserved_cost > 0 or
                reserved_turns > 0 or reserved_tool_calls > 0)"""),
                {"i": run_id},
            )
        ).rowcount
        await c.execute(
            text(
                "update run_steps set status = :s, finished_at = now(), error_code = :c where run_id = :i and status = 'running'"
            ),
            {"i": run_id, "s": "cancelled" if status == "cancelled" else "failed", "c": code},
        )
        await c.execute(
            text("update human_requests set status = 'cancelled' where run_id = :i and status = 'pending'"), {"i": run_id}
        )
        if status == "failed":
            await self._append_step_failure(c, run_id, project_id, code)
        ended_seq = await run_service.append_event(
            c,
            run_id,
            project_id,
            event,
            {**data, **({"code": code} if code else {}), **({"chargedLeakedReservations": charged} if charged else {})},
        )
        await c.execute(
            text(
                "insert into outbox_events (aggregate_type, aggregate_id, event_type, payload) values "
                "('run', :i, :t, cast(:p as jsonb))"
            ),
            {"i": str(run_id), "t": event, "p": json.dumps({"code": code})},
        )
        if self._s.run_summary_enabled:  # a background job writes it: the run's ending never waits for a model
            await run_summary_service.schedule(
                c,
                run_id,
                project_id,
                status,
                ended_seq,
                queue=self._s.worker_queue,
                max_attempts=self._s.worker_job_max_attempts,
            )
        return True

    async def _append_step_failure(self, c: AsyncConnection, run_id: UUID, project_id: UUID, code: str | None) -> None:
        """The step the run stopped in (started, never completed) is reported as failed, with the tokens it used. Read from
        the journal, not run_steps: a resumed step does not start again."""
        step_key = (
            await c.execute(
                text(
                    "select r.current_step_key from runs r where r.id = :i and exists (select 1 from run_events e where "
                    "e.run_id = r.id and e.step_key = r.current_step_key and e.type = 'step.started') and not exists "
                    "(select 1 from run_events e where e.run_id = r.id and e.step_key = r.current_step_key "
                    "and e.type = 'step.completed')"
                ),
                {"i": run_id},
            )
        ).scalar()
        if step_key is None:
            return
        data: dict[str, Any] = {"code": code}
        if usage := await usage_service.step_tokens(c, run_id, step_key):
            data["tokenUsage"] = usage
        await run_service.append_event(c, run_id, project_id, "step.failed", data, step_key=step_key)

    async def _finalize_waiting(self, run: dict[str, Any], pending: int, job: q.Job | None = None) -> None:
        fence, owner = self._fence(job)
        async with self._e.begin() as c:
            row = (
                await c.execute(
                    text(
                        "update runs set status = 'awaiting_approval', lease_owner = null, row_version = row_version + 1 "  # noqa: S608
                        "where id = :i and status = 'running'" + fence + " returning 1"
                    ),
                    {"i": run["id"], **owner},
                )
            ).first()
            if row is None:  # a cancel request arrived while we were pausing: honour it instead
                await self._finish_row(c, run["id"], run["project_id"], "cancelled", None, "run.cancelled", {}, job)
                return
            await run_service.append_event(c, run["id"], run["project_id"], "run.awaiting_approval", {"pending": pending})
            await c.execute(
                text(
                    "insert into outbox_events (aggregate_type, aggregate_id, event_type, payload) values "
                    "('run', :i, 'run.awaiting_approval', cast(:p as jsonb))"
                ),
                {"i": str(run["id"]), "p": json.dumps({"pending": pending})},
            )

    async def _finalize_failure(self, run: dict[str, Any], job: q.Job, code: str, detail: dict[str, Any] | None = None) -> None:
        status, event = ("cancelled", "run.cancelled") if code == CANCELLED else ("failed", "run.failed")
        # what people are told (a known control-flow failure) and the safe facts behind it, e.g. which loop ran out
        data = {"message": FAILURE_MESSAGES[code]} if code in FAILURE_MESSAGES else {}
        if detail:
            data["detail"] = detail
        async with self._e.begin() as c:
            error = None if status == "cancelled" else code
            await self._finish_row(c, run["id"], run["project_id"], status, error, event, data, job)

    async def _finalize_success(self, run: dict[str, Any], job: q.Job, output: dict[str, Any] | None) -> None:
        text_out = json.dumps(output, default=str, ensure_ascii=False)
        data: dict[str, Any] = {"output": output}
        if len(text_out) > self._s.run_output_max_chars:
            data = {"output": {"truncated": True, "preview": text_out[: self._s.run_output_max_chars]}}
        async with self._e.begin() as c:
            if not await self._finish_row(c, run["id"], run["project_id"], "completed", None, "run.completed", data, job):
                return
        with contextlib.suppress(Exception):  # pruning is housekeeping; never fail a completed run over it
            await (await self._storage(run)).prune(keep_latest=self._s.checkpoint_keep_latest)

    # -- execution ----------------------------------------------------------------------------------------------------------
    async def _storage(self, run: dict[str, Any], job: q.Job | None = None) -> PostgresCheckpointStorage:
        try:
            keys = await load_checkpoint_keyring(self._s, self._secrets)
        except CheckpointKeyUnavailableError:  # nothing configured on this node: it cannot checkpoint safely
            raise RunTerminatedError("checkpoint.key_unavailable") from None
        return PostgresCheckpointStorage(
            self._e,
            CheckpointContext(run["id"], run["project_id"], run["workflow_id"], run["initiated_by"]),
            keys,
            max_bytes=self._s.checkpoint_max_bytes,
            allowed_types=CHECKPOINT_TYPES,
            worker_id=self.owner,
            job_id=job.id if job else None,
        )

    async def _defer(self, run: dict[str, Any], job: q.Job, code: str) -> bool:
        """Hand a checkpoint this node cannot verify to a later attempt. False once attempts are exhausted."""
        if job.attempts >= job.max_attempts:
            return False
        fence, owner = self._fence(job)
        async with self._e.begin() as c:
            row = (
                await c.execute(
                    text(
                        "update runs set status = 'queued', lease_owner = null, row_version = row_version + 1 "  # noqa: S608
                        "where id = :i and status = 'running'" + fence + " returning 1"
                    ),
                    {"i": run["id"], **owner},
                )
            ).first()
            if row is None:
                return False
            await q.defer(c, job.id, self.owner, self._s.worker_retry_delay_seconds * job.attempts, code)
        log.warning("job_deferred", code=code, **self._job_fields(run, job))
        return True

    async def _cancel_requested(self, run_id: UUID) -> bool:
        async with self._e.connect() as c:
            return (
                await c.execute(
                    text("select cancel_requested_at is not null or status = 'cancelling' from runs where id = :i"), {"i": run_id}
                )
            ).scalar_one()

    async def _run(self, run: dict[str, Any], job: q.Job, state: RunFailureState, observer: RunObserver) -> dict[str, Any] | None:
        snap, rid, pid = run["config_snapshot"], run["id"], run["project_id"]
        if self._clients is None:
            raise RunTerminatedError("llm.client_unavailable")
        async with self._e.connect() as c:
            definition = (
                await c.execute(text("select definition from workflow_versions where id = :v"), {"v": run["workflow_version_id"]})
            ).scalar_one()
            specs = await load_specs_from_snapshot(c, pid, definition, snap)
            initiator = (await c.execute(text("select initiated_by from runs where id = :i"), {"i": rid})).scalar_one()
            cfg_ids = sorted({UUID(s.resolved.llm_configuration_id) for s in specs.values()})
            observer.providers = {
                str(i): p
                for i, p in (
                    await c.execute(text("select id, provider from llm_configurations where id = any(:ids)"), {"ids": cfg_ids})
                ).all()
            }
        b = run["budget"]
        limits = Limits(
            max_tokens=int(b["max_tokens"]),
            max_cost=Decimal(b["max_cost"]),
            max_turns=int(b["max_turns"]),
            max_tool_calls=int(b["max_tool_calls"]),
        )
        tool_egress = self._egress.for_tools()  # model calls keep the host allow-list
        executor = RestToolExecutor(tool_egress, max_output_chars=self._s.tool_max_output_chars)

        journal = self._tool_hook(run)
        mcp = (
            None
            if self._mcp is None
            else McpToolExecutor(
                self._mcp,
                self._cipher,
                request_timeout_seconds=self._s.egress_total_timeout_seconds,
                tokens=self._entra_tokens,
            )
        )

        def gate(ctx: RunToolContext) -> ToolGate:
            return ToolGate(
                self._e,
                ctx,
                secrets=self._secrets,
                cipher=self._cipher,
                egress=tool_egress,
                executor=executor,
                state=state,
                journal=journal,
                mcp=mcp,
            )

        passes: dict[str, int] = {}  # current pass of each step on a loop (shared by the runtime and the tool gates)
        context = ContextConfig(snap.get("context"), ContextSettings.from_settings(self._s))
        log.info("context_settings", run_id=str(rid), snapshot="context" in snap, **context.as_dict())
        searches = context.any("retrieval_enabled") or context.any("backend_retrieval_enabled")
        embedder = await build_embedder(self._s, self._clients, observer) if searches else None
        retrieval = self._retrieval(run, definition, context, embedder)
        factory = AgentFactory(
            self._e,
            RunScope(rid, pid, initiator, limits),
            client_factory=await self._clients.prepare(specs.values(), state),
            gate_factory=gate,
            state=state,
            observer=observer,
            dedupe_tool_results=self._s.context_tool_result_dedupe_min_chars,
            retrieval=retrieval,
            journal=journal,
            pass_of=lambda step_key: passes.get(step_key, 1),
        )
        rt = RunRuntime(
            rid,
            factory,
            specs,
            observer.traced_gate(gate(RunToolContext(rid, pid, None, initiator, limits, None)), None, agent_name=None),
            state,
            on_step=self._step_hook(run, state),
            passes=passes,
        )
        storage = await self._storage(run, job)
        name = workflow_name(str(run["workflow_id"]), snap["workflow"]["version"])
        policy = run["approval_policy"] or {"mode": "ask"}
        latest = await storage.get_latest(workflow_name=name)
        responses: dict[str, Any] = {}
        if latest is not None and latest.pending_request_info_events:
            async with self._e.connect() as c:
                await keep_waiting_tools(c, pid, specs, _tools_awaiting_approval(latest))
            responses = await self._decided_responses(rid, latest)  # resuming after human decisions
            await self._trace_decisions(observer.root, rid, responses.keys())
        if latest is not None:
            passes.update(passes_from_state(getattr(latest, "state", None)))  # a resumed loop continues its passes
        outputs = RunOutputStore(self._e, rid, pid, run["workflow_id"], run["attempt"])
        compactor = await self._compactor(run, specs, limits, state, observer, outputs, context, embedder, retrieval)
        if orchestration_step(definition) is not None:
            boundary = ContextBoundary(ContextEngine(outputs), compactor)  # the same policies a graph step's reads go through
            return await self._run_orchestration(
                run, job, state, observer, rt, storage, name, definition, specs, latest, responses, boundary
            )
        while True:
            wf = compile_workflow(
                definition,
                name=name,
                runtime=rt,
                checkpoint_storage=storage,
                outputs=outputs,
                compactor=compactor,
            )
            if responses:
                coro = wf.run(responses=responses, checkpoint_id=latest.checkpoint_id, checkpoint_storage=storage)
            elif latest is not None:
                coro = wf.run(checkpoint_id=latest.checkpoint_id, checkpoint_storage=storage)
            else:
                coro = wf.run(RunInput(run["instruction"], dict(run["inputs"] or {})))
            result = await self._supervise(asyncio.create_task(guard_loops(coro)), run, job, state)
            pending = result.get_request_info_events()
            if not pending:
                produced = result.get_outputs()
                return produced[0] if produced else None
            responses, surfaced = await self._triage(run, pending, definition, specs, policy, pass_of=rt.pass_of)
            observer.root.event(
                "hitl.requests",
                metadata={"pending": len(pending), "awaiting_human": surfaced, "auto_decided": len(responses)},
            )
            if surfaced:
                raise AwaitingHumanError(surfaced)
            latest = await storage.get_latest(workflow_name=name)  # everything was auto-approved: continue in-process

    async def _run_orchestration(
        self,
        run: dict[str, Any],
        job: q.Job,
        state: RunFailureState,
        observer: RunObserver,
        rt: RunRuntime,
        storage: PostgresCheckpointStorage,
        name: str,
        definition: dict[str, Any],
        specs: dict[str, AgentSpec],
        latest: Any,
        responses: dict[str, Any],
        boundary: ContextBoundary,
    ) -> dict[str, Any] | None:
        """Group Chat / Handoff / Magentic: MAF's orchestration workflow, followed through its event stream. It pauses for
        people, is approved, resumes and fails exactly like a graph workflow; only how it runs differs."""
        policy = run["approval_policy"] or {"mode": "ask"}
        step = orchestration_step(definition)
        assert step is not None  # noqa: S101 - the caller checked
        async with self._e.connect() as c:  # a resumed Handoff run keeps counting toward its limit
            taken = (
                await c.execute(
                    text("select count(*) from run_events where run_id = :i and type = 'orchestration.handoff'"),
                    {"i": run["id"]},
                )
            ).scalar_one()
        emit = self._orchestration_hook(run, step["key"], state)
        while True:
            orch = compile_orchestration(
                definition, name=name, runtime=rt, checkpoint_storage=storage, handoffs_taken=taken, boundary=boundary, emit=emit
            )
            if responses:
                kw: dict[str, Any] = {
                    "responses": responses,
                    "checkpoint_id": latest.checkpoint_id,
                    "checkpoint_storage": storage,
                }
            elif latest is not None:
                kw = {"checkpoint_id": latest.checkpoint_id, "checkpoint_storage": storage}
            else:
                kw = {"message": input_messages(run["instruction"], dict(run["inputs"] or {}), list(step.get("reads") or []))}
            result = await self._supervise(asyncio.create_task(run_orchestration(orch, rt, emit, **kw)), run, job, state)
            pending = result.get_request_info_events()
            if not pending:
                produced = result.get_outputs()
                return produced[0] if produced else None
            responses, surfaced = await self._triage(run, pending, definition, specs, policy, orchestration=orch)
            observer.root.event(
                "hitl.requests",
                metadata={"pending": len(pending), "awaiting_human": surfaced, "auto_decided": len(responses)},
            )
            if surfaced:
                raise AwaitingHumanError(surfaced)
            latest = await storage.get_latest(workflow_name=name)  # everything was auto-approved: continue in-process
            taken = orch.handoffs.taken if orch.handoffs is not None else 0

    def _orchestration_hook(self, run: dict[str, Any], step_key: str, state: RunFailureState):
        """Journals an orchestration's own events (agent turns, handoffs, plan updates) under its step and agent."""

        async def emit(kind: str, agent_id: str | None, data: dict[str, Any]) -> None:
            shown = {k: self._event_text(v) if isinstance(v, str) else v for k, v in data.items()}
            async with self._e.begin() as c:
                await run_service.append_event(
                    c, run["id"], run["project_id"], kind, shown, step_key=step_key, agent_id=UUID(agent_id) if agent_id else None
                )
            if await self._cancel_requested(run["id"]):
                state.fail(CANCELLED)  # the next model call / tool call / turn refuses to start

        return emit

    def _retrieval(
        self, run: dict[str, Any], definition: dict[str, Any], context: ContextConfig, embedder: Any
    ) -> RetrievalService | None:
        if not (context.any("compaction_enabled") and context.any("retrieval_enabled")):
            return None
        s = self._s
        policy = RetrievalPolicy(
            s.context_retrieval_chunk_tokens,
            s.context_retrieval_max_results,
            s.context_retrieval_min_similarity,
            context.default.retrieval_strategy,
        )
        return RetrievalService(self._e, run["id"], run["project_id"], definition, policy, embedder)

    async def _compactor(
        self,
        run: dict[str, Any],
        specs: dict[str, AgentSpec],
        limits: Limits,
        state: RunFailureState,
        observer: RunObserver,
        outputs: RunOutputStore,
        context: ContextConfig,
        embedder: Any,
        retrieval: RetrievalService | None,
    ) -> OutputCompactor | None:
        if not context.any("compaction_enabled") or self._clients is None:
            return None
        extractor = await build_extractor(
            self._e,
            self._s,
            prepare_clients=self._clients.prepare,
            observer=observer,
            run_id=run["id"],
            project_id=run["project_id"],
            run_limits=limits,
            discover=lambda c, cfg_id, model: model_discovery_service.context_capacity(
                c, self._cipher, self._egress, cfg_id, model
            ),
        )
        # each agent's own ceiling here (its turns); the configured call limit is applied per step by the compactor
        calls = max((s.resolved.max_turns for s in specs.values()), default=0) if context.any("retrieval_enabled") else 0
        return OutputCompactor(
            CompactionPolicy.from_settings(self._s),
            consumer_profiles(specs, max_retrieval_calls=calls, retrieval_tool=RETRIEVAL_TOOL_NAME),
            str(run["id"]),
            config=context,
            cache=outputs,
            extractor=extractor,
            trace=observer.root,
            halted=lambda: state.code,
            semantic=None
            if embedder is None
            else semantic_search(
                embedder, self._s.context_retrieval_min_similarity, self._s.context_retrieval_chunk_tokens * CHARS_PER_TOKEN
            ),
            activity=None if retrieval is None else retrieval.activity_of,
        )

    # -- human decisions ----------------------------------------------------------------------------------------------------
    async def _decided_responses(self, run_id: UUID, latest: Any) -> dict[str, Any]:
        responses: dict[str, Any] = {}
        async with self._e.connect() as c:
            for rid, ev in latest.pending_request_info_events.items():
                row = (
                    await c.execute(
                        text("select status, decision, kind from human_requests where run_id = :r and maf_request_id = :m"),
                        {"r": run_id, "m": rid},
                    )
                ).first()
                st = row[0] if row else None
                if isinstance(ev.data, HumanQuestion):
                    if st != "provided":
                        raise AwaitingHumanError(1)
                    responses[rid] = step_answer(row[1] or {})
                    continue
                if row is not None and row[2] == "input":  # an agent's ask_human: one request per question of the call
                    states = (
                        (
                            await c.execute(
                                text(
                                    "select status from human_requests where run_id = :r and kind = 'input' "
                                    "and (maf_request_id = :m or arguments->>'batchOf' = :m)"
                                ),
                                {"r": run_id, "m": rid},
                            )
                        )
                        .scalars()
                        .all()
                    )
                    waiting = sum(s not in ("provided", "expired") for s in states)
                    if waiting:
                        raise AwaitingHumanError(waiting)
                    # Nobody answered any of them in time (N-22): the call is rejected and the tool never runs. Otherwise it
                    # runs and returns the answers.
                    responses[rid] = ev.data.to_function_approval_response("provided" in states)
                    continue
                if st not in ("approved", "rejected", "expired"):
                    raise AwaitingHumanError(1)  # a decision is still missing: stay paused
                # `expired` (N-22) is an automatic rejection: the tool is NEVER executed
                responses[rid] = ev.data.to_function_approval_response(st == "approved")
        return responses

    async def _triage(
        self,
        run: dict[str, Any],
        pending: list[Any],
        definition: dict[str, Any],
        specs: dict[str, AgentSpec],
        policy: dict[str, Any],
        *,
        pass_of: Callable[[str], int] = lambda _k: 1,
        orchestration: Orchestration | None = None,
    ) -> tuple[dict[str, Any], int]:
        """Record every pending request. Auto-approve only what the run's explicit policy allows; the rest is surfaced.
        In an orchestration the request comes from a participant or role agent (its executor is named after the agent)."""
        responses: dict[str, Any] = {}
        surfaced = 0
        steps = {s["key"]: s for s in definition["steps"]}
        for ev in pending:
            data = ev.data
            if isinstance(data, HumanQuestion):
                await self._record_question(run, ev.request_id, data)
                surfaced += 1  # a question is never auto-answered
                continue
            if getattr(data, "type", None) != "function_approval_request":
                raise RunTerminatedError("hitl.unsupported_request")
            call = data.function_call
            if orchestration is not None:
                step_key, origin = request_origin(orchestration, ev.source_executor_id)
                agent_id = UUID(origin) if origin else None
            else:
                step_key, _, idx = ev.source_executor_id.partition(".agent.")
                step = steps.get(step_key, {})
                agent_ids = step.get("parallelAgentIds") or ([step["agentId"]] if step.get("agentId") else [])
                agent_id = UUID(agent_ids[int(idx or 0)]) if agent_ids else None
            args = call.parse_arguments() if hasattr(call, "parse_arguments") else (call.arguments or {})
            asked = await self._triage_question(run, ev, call, args, step_key, agent_id, pass_of(step_key))
            if isinstance(asked, int):
                surfaced += asked  # a question is NEVER auto-answered, whatever the run's approval policy says
                continue
            if asked == "invalid":
                responses[ev.request_id] = data.to_function_approval_response(False)  # the model is told the call was rejected
                continue
            async with self._e.begin() as c:
                effect = await human_request_service.tool_effect(c, run["project_id"], call.name)
                personal = await mcp_store.personal_tool_names(c, run["project_id"], [call.name])
                auto = auto_approves(policy, effect, starters_account=bool(personal))
                inserted = (
                    await c.execute(
                        text(
                            """insert into human_requests (run_id, project_id, maf_request_id, kind, status, agent_id, step_key,
                                tool_name, arguments, decided_at, decision, decided_via, expires_at)
                            values (:r, :p, :m, 'approval', :st, :a, :k, :t, cast(:args as jsonb), case when :auto then now() end,
                                    case when :auto then cast(:dec as jsonb) end, case when :auto then 'approve_all' end,
                                    case when :auto or cast(:exp as double precision) is null then null
                                         else now() + make_interval(secs => cast(:exp as double precision)) end)
                            on conflict (run_id, maf_request_id) do nothing returning 1"""
                        ),
                        {
                            "r": run["id"],
                            "p": run["project_id"],
                            "m": ev.request_id,
                            "st": "approved" if auto else "pending",
                            "a": agent_id,
                            "k": step_key,
                            "t": call.name,
                            "args": json.dumps(redact_arguments(args), default=str),
                            "auto": auto,
                            "exp": self._s.approval_expiry_seconds,  # N-22: None = never expires
                            "dec": json.dumps({"decision": "approve", "reason": "run approval policy"}),
                        },
                    )
                ).first()
                if inserted is not None:
                    await run_service.append_event(
                        c,
                        run["id"],
                        run["project_id"],
                        "approval.auto_approved" if auto else "approval.requested",
                        {"tool": call.name},
                        step_key=step_key,
                        agent_id=agent_id,
                    )
                    if auto:
                        await audit_service.record(
                            c,
                            actor=None,
                            action="run.approval_auto",
                            target_type="run",
                            target_id=str(run["id"]),
                            project_id=run["project_id"],
                            actor_kind="system",
                            details={"tool": call.name, "policy": policy},
                        )
            if auto:
                responses[ev.request_id] = data.to_function_approval_response(True)
            else:
                surfaced += 1
        return responses, surfaced

    async def _triage_question(
        self, run: dict[str, Any], ev: Any, call: Any, args: Any, step_key: str, agent_id: UUID | None, pass_number: int = 1
    ) -> int | str | None:
        """None = not an ask_human call. A number = that many questions of the call were put to a person. 'invalid' = the
        model's arguments are not valid questions (rejected without bothering anyone).

        Each question is its own input request, so it is shown, answered, expired and cancelled like any other; they share the
        call's id, and the run resumes the call once all of them are settled. They are recorded in one transaction."""
        if call.name != ASK_HUMAN_NAME:  # the name is reserved: it is always the built-in question
            return None
        async with self._e.begin() as c:
            if ask_human_problems(args):
                await run_service.append_event(
                    c, run["id"], run["project_id"], "input.invalid_question", {"tool": call.name}, step_key=step_key
                )
                return "invalid"
            questions = read_agent_questions(args)
            call_id = qualify_call_id(agent_id, step_key, call.call_id, pass_number)
            for position, asked in enumerate(questions):
                stored = {"callId": call_id, **asked.details}
                if is_question_list(args):
                    stored |= {"batchOf": ev.request_id, "position": position}
                request_id = (
                    await c.execute(
                        text(
                            """insert into human_requests (run_id, project_id, maf_request_id, kind, status, agent_id,
                                step_key, tool_name, arguments, question, options, expires_at)
                            values (:r, :p, :m, 'input', 'pending', :a, :k, :t, cast(:args as jsonb), :q, cast(:o as jsonb),
                                    case when cast(:exp as double precision) is null then null
                                         else now() + make_interval(secs => cast(:exp as double precision)) end)
                            on conflict (run_id, maf_request_id) do nothing returning id"""
                        ),
                        {
                            "r": run["id"],
                            "p": run["project_id"],
                            "m": ev.request_id if position == 0 else f"{ev.request_id}#{position}",
                            "a": agent_id,
                            "k": step_key,
                            "t": call.name,
                            "args": json.dumps(stored),
                            "q": asked.question,
                            "exp": self._s.agent_question_expiry_seconds,  # N-22: None = never expires
                            "o": json.dumps(asked.options) if asked.options is not None else None,
                        },
                    )
                ).scalar()
                if request_id is not None:
                    await run_service.append_event(
                        c,
                        run["id"],
                        run["project_id"],
                        "input.requested",
                        {"tool": call.name, "requestId": str(request_id)},  # requests of one call share their time
                        step_key=step_key,
                        agent_id=agent_id,
                    )
        return len(questions)

    async def _record_question(self, run: dict[str, Any], request_id: str, q: HumanQuestion) -> None:
        async with self._e.begin() as c:
            inserted = (
                await c.execute(
                    text(
                        """insert into human_requests (run_id, project_id, maf_request_id, kind, status, step_key, question,
                            options)
                        values (:r, :p, :m, 'input', 'pending', :k, :q, cast(:o as jsonb))
                        on conflict (run_id, maf_request_id) do nothing returning 1"""
                    ),
                    {
                        "r": run["id"],
                        "p": run["project_id"],
                        "m": request_id,
                        "k": q.step_key,
                        "q": q.question,
                        "o": json.dumps(q.options) if q.options is not None else None,
                    },
                )
            ).first()
            if inserted is not None:
                await run_service.append_event(c, run["id"], run["project_id"], "input.requested", {}, step_key=q.step_key)

    def _event_text(self, value: str) -> str:
        limit = self._s.run_output_max_chars
        return value if len(value) <= limit else f"{value[:limit]}\n\n[truncated]"

    def _tool_hook(self, run: dict[str, Any]):
        async def hook(kind: str, ctx: RunToolContext, data: dict[str, Any]) -> None:
            if "result" in data:
                data = data | {"result": self._event_text(data["result"])}
            async with self._e.begin() as c:
                await run_service.append_event(
                    c, run["id"], run["project_id"], f"tool.{kind}", data, step_key=ctx.step_key, agent_id=ctx.agent_id
                )

        return hook

    def _step_hook(self, run: dict[str, Any], state: RunFailureState):
        async def hook(kind: str, step_key: str, data: dict[str, str] | None = None) -> None:
            async with self._e.begin() as c:
                if kind == "started":
                    attempt = (await c.execute(text("select attempt from runs where id = :i"), {"i": run["id"]})).scalar_one()
                    await c.execute(text("update runs set current_step_key = :k where id = :i"), {"k": step_key, "i": run["id"]})
                    await c.execute(
                        text(
                            "insert into run_steps (run_id, step_key, attempt, status, started_at) values (:i, :k, :a, "
                            "'running', now()) on conflict (run_id, step_key, attempt) do update set status = 'running', "
                            "started_at = now(), finished_at = null"
                        ),
                        {"i": run["id"], "k": step_key, "a": attempt},
                    )
                else:
                    await c.execute(
                        text(
                            "update run_steps set status = 'completed', finished_at = now() where run_id = :i and "
                            "step_key = :k and status = 'running'"
                        ),
                        {"i": run["id"], "k": step_key},
                    )
                # bounded JSON: stored as objects, never cut like free text (`loop`, `iteration`: a step on a loop)
                structured = ("context", "contextCheck", "loop", "iteration")
                event: dict[str, Any] = {
                    k: json.loads(v) if k in structured else self._event_text(v) for k, v in (data or {}).items()
                }
                if "input" in event:
                    event["exactInput"] = True  # this is what the step received, so screens need not infer it
                if kind == "completed" and (usage := await usage_service.step_tokens(c, run["id"], step_key)):
                    event["tokenUsage"] = usage
                await run_service.append_event(c, run["id"], run["project_id"], f"step.{kind}", event, step_key=step_key)
            if await self._cancel_requested(run["id"]):
                state.fail(CANCELLED)  # the next step / model call / tool call refuses to start

        return hook

    async def _supervise(self, task: asyncio.Task, run: dict[str, Any], job: q.Job, state: RunFailureState):
        hb = self._s.worker_heartbeat_seconds
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=hb)
                if task.done():
                    break
                if not await q.heartbeat(self._e, job.id, self.owner, self._s.worker_lease_seconds):
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    raise LeaseLostError
                if await self._cancel_requested(run["id"]):
                    state.fail(CANCELLED)
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    raise RunTerminatedError(CANCELLED)
        except asyncio.CancelledError:  # our own task cancelled (shutdown): stop the workflow too
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise
        return task.result()
