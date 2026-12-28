from contextlib import asynccontextmanager
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

from nexus.application import audit_service
from nexus.application.tool_executor import ToolResult, argument_problems
from nexus.domain.budgets import Limits
from nexus.domain.tools import execution_schema, is_project_scoped, model_schema
from nexus.maf.middleware import RunFailureState
from nexus.maf.tools import RunToolContext, ToolGate, compile_tool

STORED = {
    "type": "object",
    "required": ["project_id", "query"],
    "properties": {"query": {"type": "string"}, "project_id": {"type": "string", "const": "another-project"}},
}


def row(name, schema=STORED):
    return {"id": "t", "name": name, "kind": "rest", "parameters_schema": schema, "requires_approval": False}


def test_every_rest_tool_with_a_project_id_is_project_scoped():
    assert is_project_scoped("rest", STORED)
    assert not is_project_scoped("rest", {"type": "object", "properties": {"query": {"type": "string"}}})
    assert not is_project_scoped("mcp", STORED)  # an MCP server's project_id names something of its own


def test_the_model_is_not_asked_for_the_project():
    for name in ("rag_search", "create_report"):
        shown = compile_tool(row(name)).parameters()

        assert "project_id" not in shown["properties"]
        assert shown["required"] == ["query"]


def test_the_stored_project_id_no_longer_constrains_the_call():
    assert execution_schema(STORED)["properties"]["project_id"] == {"type": "string"}
    assert "const" in STORED["properties"]["project_id"]  # the stored definition is left alone
    assert model_schema({"type": "object"}) == {"type": "object", "properties": {}}


class NoDatabase:
    """Stands in for the engine: the gate's bookkeeping writes go nowhere."""

    @asynccontextmanager
    async def begin(self):
        yield AsyncMock()


async def test_the_call_goes_out_with_the_runs_project(monkeypatch):
    sent = []

    class Executor:
        async def execute(self, tool, arguments, *, secret):
            sent.append((arguments, argument_problems(tool["parameters_schema"], arguments)))
            return ToolResult(True, "found")

    tool = row("rag_search") | {"vault": None, "ciphertext": None, "target": "https://rag.example/v1/chat"}
    monkeypatch.setattr(ToolGate, "_authorize", AsyncMock(return_value=tool))
    monkeypatch.setattr(ToolGate, "_start", AsyncMock(return_value=([], None)))
    monkeypatch.setattr(audit_service, "record", AsyncMock())
    run_project = uuid4()
    gate = ToolGate(
        NoDatabase(),
        RunToolContext(
            uuid4(), run_project, uuid4(), uuid4(), Limits(max_tokens=1, max_cost=Decimal(1), max_turns=1, max_tool_calls=1), None
        ),
        secrets=None,
        egress=AsyncMock(),
        executor=Executor(),
        state=RunFailureState(),
    )

    await gate.run(str(uuid4()), "rag_search", "c1", {"query": "scope", "project_id": "another-project"})

    assert sent == [({"query": "scope", "project_id": str(run_project)}, [])]
