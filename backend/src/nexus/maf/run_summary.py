"""Writes the summary of a finished run: one model call, made by a background job after the run has ended.

* The model is the one the run's own agents already use (the agent that made the run's latest successful call), through the
  same egress-pinned provider client, so every provider NEXORA supports works and nothing is configured twice.
* The call is recorded like every other model call (`llm_call_usage` row; a Langfuse generation with input, cached and output
  tokens) in the SAME trace as the run. It is not charged to the run's budget and takes no turn: the run is already over.
* It reads the run's record and writes only `run_summaries`. A failure of any kind is stored as a code (never provider text)
  and never changes the run's status, journal or outputs."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, Protocol
from uuid import UUID

import structlog
from agent_framework import Agent
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application import run_summary_service as svc
from nexus.application.tracing import Tracer
from nexus.core.config import Settings
from nexus.domain.config_resolution import ResolvedConfig
from nexus.domain.llm_providers import runtime_options
from nexus.domain.run_summary import INSTRUCTIONS, clean_summary, fit_facts
from nexus.domain.usage import Pricing, usage_from_details
from nexus.maf.agents import AgentSpec
from nexus.maf.middleware import RunFailureState
from nexus.maf.observability import AgentSlot, RunObserver, UsageChatMiddleware
from nexus.maf.prompt_metrics import CHARS_PER_TOKEN, estimated_tokens

log = structlog.get_logger()
SUMMARY_AGENT_ID = UUID(int=0)  # the summary is nobody's step: its usage is the run's, not one agent's
INPUT_SHARE_OF_WINDOW = 0.6  # of the model's window the facts may fill; the rest is for the instructions and the reply


class SummaryJob(Protocol):
    """The part of a background job this module uses (nexus.worker.queue.Job)."""

    @property
    def run_id(self) -> UUID: ...


class SummaryError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class RunSummarizer:
    def __init__(
        self,
        engine: AsyncEngine,
        settings: Settings,
        clients: Any,  # ClientProvider: `prepare(specs, state)` -> a lookup of provider chat clients
        tracer: Tracer,
        trace_args: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    ) -> None:
        self._e, self._s, self._clients, self._tracer, self._trace_args = engine, settings, clients, tracer, trace_args

    async def summarize(self, job: SummaryJob) -> None:
        """Never raises (except for a worker shutdown): the outcome is the row's status."""
        if job.run_id is None:
            return
        claim = await svc.claim(self._e, job.run_id, job.id, stale_seconds=self._s.run_summary_stale_seconds)
        if claim is None:  # written already, or being written: a retried or re-delivered event never writes a second one
            log.info("run_summary_skipped", run_id=str(job.run_id), job_id=str(job.id))
            return
        try:
            await asyncio.wait_for(self._write(claim), self._s.run_summary_timeout_seconds)
        except asyncio.CancelledError:
            raise  # shutdown: the claim stays with this job, which is delivered again
        except TimeoutError:
            await self._failed(claim, "summary.timed_out", None)
        except SummaryError as e:
            await self._failed(claim, e.code, None)
        except Exception as e:  # noqa: BLE001 - boundary: a summary never fails anything else
            await self._failed(claim, "summary.failed", e)

    async def _failed(self, claim: svc.Claim, code: str, error: Exception | None) -> None:
        log.warning("run_summary_failed", run_id=str(claim.run_id), code=code, error_type=type(error).__name__ if error else None)
        try:
            await svc.store_failure(self._e, claim, code)
        except Exception as e:  # noqa: BLE001
            log.error("run_summary_state_not_stored", run_id=str(claim.run_id), error_type=type(e).__name__)

    async def _write(self, claim: svc.Claim) -> None:
        async with self._e.connect() as c:
            run = (
                (
                    await c.execute(
                        text(
                            "select id, project_id, workflow_id, initiated_by, attempt, config_snapshot, status from runs "
                            "where id = :r and project_id = :p"
                        ),
                        {"r": claim.run_id, "p": claim.project_id},
                    )
                )
                .mappings()
                .first()
            )
        if run is None:
            raise SummaryError("summary.run_missing")
        if run["status"] != claim.run_status:  # resumed since it ended: its next ending gets its own summary
            raise SummaryError("summary.run_active")
        agents: dict[str, Any] = (run["config_snapshot"] or {}).get("agents") or {}
        agent_id = await svc.chosen_agent(self._e, claim.run_id, agents)
        if agent_id is None:
            raise SummaryError("summary.no_model")
        resolved = ResolvedConfig.from_snapshot(agents[agent_id]["config"])
        state = RunFailureState()
        spec = AgentSpec(SUMMARY_AGENT_ID, claim.project_id, "run-summary", INSTRUCTIONS, resolved)
        client = (await self._clients.prepare([spec], state))(spec)  # the egress-pinned client of the run's own model
        provider = await self._provider(resolved.llm_configuration_id)

        max_output = min(self._s.run_summary_max_output_tokens, resolved.max_output_tokens)
        window = resolved.context_tokens - max_output - estimated_tokens(len(INSTRUCTIONS))
        input_tokens = min(self._s.run_summary_max_input_tokens, int(window * INPUT_SHARE_OF_WINDOW))
        if input_tokens < 500:
            raise SummaryError("summary.model_window_too_small")
        prompt = fit_facts(await svc.collect_facts(self._e, claim), input_tokens * CHARS_PER_TOKEN)

        trace = await self._trace_args(dict(run))
        with self._tracer.run_trace(**trace) as root:
            span = root.child(
                "run-summary",
                "span",
                metadata={
                    "workflow_run_id": str(claim.run_id),
                    "run_status": claim.run_status,
                    "model": resolved.model_id,
                    "model_provider": provider,
                    "prompt_chars": len(prompt),
                },
            )
            observer = RunObserver(
                self._e,
                claim.run_id,
                claim.project_id,
                run["workflow_id"],
                run["attempt"],
                state,
                tracer=self._tracer,
                root=span,
                providers={resolved.llm_configuration_id: provider} if provider else {},
            )
            try:
                reply = await self._ask(client, resolved, provider, observer, prompt, max_output)
            except BaseException as e:
                span.update(level="ERROR", status_message=state.code or type(e).__name__)
                span.end()
                if isinstance(e, Exception) and state.code and not isinstance(e, SummaryError):
                    raise SummaryError(state.code) from None  # a stable code from the transport, e.g. llm.rate_limited
                raise
            usage = usage_from_details(reply.usage_details)
            summary = clean_summary(reply.text)
            span.update(
                output=self._tracer.mask(summary) if self._tracer.capture_content else None,
                usage={"input": (usage.input_tokens or 0) - (usage.cached_input_tokens or 0), "output": usage.output_tokens or 0}
                if usage.reported
                else None,
                metadata={
                    "input_tokens": usage.input_tokens,
                    "cached_input_tokens": usage.cached_input_tokens,
                    "output_tokens": usage.output_tokens,
                },
                level=None if summary else "WARNING",
                status_message=None if summary else "the model returned no text",
            )
            span.end()
        if summary is None:
            raise SummaryError("summary.empty")
        stored = await svc.store_success(
            self._e,
            claim,
            summary,
            provider=provider,
            model=resolved.model_id,
            usage={"input": usage.input_tokens, "cached": usage.cached_input_tokens, "output": usage.output_tokens},
        )
        log.info(
            "run_summary_written",
            run_id=str(claim.run_id),
            current=stored,
            input_tokens=usage.input_tokens,
            cached_input_tokens=usage.cached_input_tokens,
            output_tokens=usage.output_tokens,
        )

    async def _ask(
        self, client: Any, resolved: ResolvedConfig, provider: str | None, observer: RunObserver, prompt: str, max_output: int
    ) -> Any:
        agent = Agent(
            client=client,
            instructions=INSTRUCTIONS,
            name="run-summary",
            default_options={
                "model": resolved.model_id,
                "max_tokens": max_output,
                **runtime_options(provider, context_tokens=resolved.context_tokens),
            },
            middleware=[
                UsageChatMiddleware(
                    observer,
                    AgentSlot(),
                    agent_id=SUMMARY_AGENT_ID,
                    agent_name="run-summary",
                    llm_configuration_id=resolved.llm_configuration_id,
                    model=resolved.model_id,
                    pricing=Pricing(None, None),  # no model prices are kept
                    step_key=None,
                    instructions=INSTRUCTIONS,
                )
            ],
        )
        return await agent.run(prompt)

    async def _provider(self, llm_configuration_id: str) -> str | None:
        async with self._e.connect() as c:
            return (
                await c.execute(text("select provider from llm_configurations where id = :i"), {"i": UUID(llm_configuration_id)})
            ).scalar()
