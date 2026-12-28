"""MAF integration of retrieval: a ContextProvider that offers `retrieve_agent_output` only to an agent that was actually
handed less than an upstream original.

`_Prepare` marks the dependency messages with what this step may retrieve (message `additional_properties`, which providers
never send to the model). The provider keeps that grant and the agent's spending in its session state, which MAF checkpoints
with the agent, so a run resumed after a pause retrieves the same versions under the same limits.
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from agent_framework import ContextProvider, FunctionTool

from nexus.application.tracing import Observation
from nexus.maf.context.engine import RETRIEVAL_PROPERTY, STEP_INPUT_PROPERTY
from nexus.maf.context.retrieval import Result, RetrievalService
from nexus.maf.tools import RETRIEVAL_TOOL_ID, TOOL_ID_KEY

log = structlog.get_logger()

TOOL_NAME = "retrieve_agent_output"
SOURCE_ID = "nexus_retrieval"

DESCRIPTION = (
    "Get original text of an earlier agent's output when the excerpt you were given does not hold something you need. Ask for "
    "the specific missing information (put exact names, ids, numbers or phrases in double quotes) or name section ids from the "
    "omitted list. Do not ask for what is already in your context, and do not ask for everything. Not needed if your excerpt "
    "is enough."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "source_output_id": {"type": "string", "description": "The name of the earlier output, as given in your context."},
        "query": {"type": "string", "description": "What you are looking for."},
        "section_ids": {
            "type": "array",
            "items": {"type": "string"},
            "description": 'Optional: sections to return whole, for example ["s3"]. ["all"] only if nothing else will do.',
        },
        "max_results": {"type": "integer", "minimum": 1, "maximum": 20},
        "cursor": {"type": "string", "description": "To continue an answer that said has_more=true."},
        "around": {"type": "integer", "minimum": 0, "maximum": 5, "description": "Also return this many neighbouring parts."},
        "max_tokens": {"type": "integer", "minimum": 100},
    },
    "required": ["source_output_id", "query"],
    "additionalProperties": False,
}

# (kind, call id, data): the run journal's "tool.<kind>" events
Report = Callable[[str, str, dict[str, Any]], Awaitable[None]]


class RetrievalContextProvider(ContextProvider):
    def __init__(
        self,
        service: RetrievalService,
        *,
        agent_id: str,
        step_key: str,
        halted: Callable[[], str | None],
        report: Report | None = None,
        trace: Callable[[], Observation] | None = None,
    ) -> None:
        super().__init__(SOURCE_ID)
        self._service, self._agent, self._step = service, agent_id, step_key
        self._halted, self._report, self._trace = halted, report, trace

    async def before_run(self, *, agent, session, context, state: dict[str, Any]) -> None:
        marks = [
            m.additional_properties[RETRIEVAL_PROPERTY]
            for m in context.input_messages
            if RETRIEVAL_PROPERTY in (m.additional_properties or {})
        ]
        if marks:  # a new execution of the step: its versions and limits replace the previous ones
            sources = {m["key"]: m["source"] for m in marks}
            if all(m.get("accumulate") for m in marks) and state.get("grant"):
                # one long conversation (an orchestration), not a new execution: earlier excerpts stay retrievable
                sources = {**state["grant"]["sources"], **sources}
            state["grant"] = {
                "sources": sources,
                **{
                    k: marks[0][k]
                    for k in ("budget_tokens", "max_calls", "max_tokens_per_call", "max_pages", "saved_tokens", "missing_terms")
                    if k in marks[0]
                },
            }
            # what was already fetched stays in the agent's history, so it is still not repeated
            before = state.get("spent", {})
            state["spent"] = {"ranges": dict(before.get("ranges", {})), "cache": dict(before.get("cache", {}))}
        elif any(STEP_INPUT_PROPERTY in (m.additional_properties or {}) for m in context.input_messages):
            state.pop("grant", None)  # a new execution that was given everything keeps no earlier permission
        grant = state.get("grant")
        if not grant:
            return
        spent = state.setdefault("spent", {})
        self._service.activity[(self._step, self._agent)] = spent.setdefault("activity", [])
        names = ", ".join(f'"{k}"' for k, v in grant["sources"].items() if not v["complete"])
        instructions = [
            "Some earlier outputs reached you as excerpts. Before relying on anything an excerpt omits, or to check an "
            f"important fact, call {TOOL_NAME} with source_output_id set to one of: {names}."
        ]
        context.extend_instructions(SOURCE_ID, instructions)
        context.extend_tools(SOURCE_ID, [self._tool(grant, spent)])

    def _tool(self, grant: dict[str, Any], spent: dict[str, Any]) -> FunctionTool:
        async def retrieve_agent_output(
            source_output_id: str = "",
            query: str = "",
            section_ids: list[str] | None = None,
            max_results: int | None = None,
            cursor: str | None = None,
            around: int = 0,
            max_tokens: int | None = None,
        ) -> str:
            paging = {"cursor": cursor, "around": around, "max_tokens": max_tokens}
            return await self._call(grant, spent, source_output_id, query, section_ids, max_results, paging)

        return FunctionTool(
            name=TOOL_NAME,
            description=DESCRIPTION,
            func=retrieve_agent_output,
            input_model=SCHEMA,
            approval_mode="never_require",
            additional_properties={TOOL_ID_KEY: RETRIEVAL_TOOL_ID},
        )

    async def _call(
        self,
        grant: dict[str, Any],
        spent: dict[str, Any],
        source: str,
        query: str,
        section_ids: list[str] | None,
        max_results: int | None,
        paging: dict[str, Any],
    ) -> str:
        if self._halted():
            return "[retrieval refused: the run is stopping]"
        source, query = str(source), str(query)[:2000]
        sections = [str(s)[:40] for s in section_ids[:50]] if isinstance(section_ids, list) else None
        call_id = f"retrieval:{uuid.uuid4()}"
        await self._journal("started", call_id, {"arguments": {"source_output_id": source[:64], "section_ids": sections}})
        span = self._trace().child(f"tool:{TOOL_NAME}", "tool") if self._trace else None
        try:
            result = await self._service.retrieve(
                step_key=self._step,
                agent_id=self._agent,
                grant=grant,
                spent=spent,
                source=source,
                query=query,
                section_ids=sections,
                max_results=max_results if isinstance(max_results, int) else None,
                cursor=str(paging["cursor"])[:40] if paging["cursor"] else None,
                around=paging["around"] if isinstance(paging["around"], int) else 0,
                max_tokens=paging["max_tokens"] if isinstance(paging["max_tokens"], int) else None,
            )
        except Exception as e:  # noqa: BLE001 - a failed retrieval is told to the model; it never fails the run
            log.warning("context_retrieval_failed", step_key=self._step, error_type=type(e).__name__)
            result = Result("Retrieval failed. Do not guess the missing information.", "error", {"source": source[:64]})
        data = {
            **result.details,
            "status": result.status,
            "requesting_agent_id": self._agent,
            "step_key": self._step,
            "step_retrieval_calls": spent.get("calls", 0),
            "step_retrieved_tokens": spent.get("tokens", 0),
            # named by the task, held by no upstream output: flagged here only, as it may be something this agent produces
            "unmatched_task_terms": grant.get("missing_terms", []),
            "initial_context_saved_tokens": grant.get("saved_tokens", 0),
            # first-request saving minus what was fetched back; later tool-loop rounds resend both (see llm_call_usage)
            "estimated_net_saved_tokens": grant.get("saved_tokens", 0) - spent.get("tokens", 0),
        }
        spent.setdefault("activity", []).append(
            {
                "status": result.status,
                "source": source[:64],
                "retrieved_tokens": result.details.get("retrieved_tokens", 0),
                "complete": result.details.get("complete", True),
            }
        )
        log.info("context_retrieval", **data)
        if span is not None:
            span.update(metadata=data, level=None if result.status in ("found", "already_provided") else "WARNING")
            span.end()
        summary = f"{result.status}: {result.details.get('results', 0)} part(s), about " + (
            f"{result.details.get('retrieved_tokens', 0)} tokens"
        )
        failed = result.status in ("denied", "unavailable", "error")
        await self._journal("failed" if failed else "completed", call_id, {"result": summary})
        return result.text

    async def _journal(self, kind: str, call_id: str, data: dict[str, Any]) -> None:
        if self._report is None:
            return
        try:
            await self._report(kind, call_id, {"tool": TOOL_NAME, "toolCallId": call_id, **data})
        except Exception as e:  # noqa: BLE001
            log.warning("tool_journal_failed", step_key=self._step, error_type=type(e).__name__)
