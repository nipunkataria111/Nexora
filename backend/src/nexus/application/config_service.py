"""Loads the configuration layers from the database and resolves them (pure logic lives in domain/config_resolution)."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.core.errors import NotFoundError
from nexus.domain.config_resolution import (
    Ceilings,
    Layer,
    ModelInfo,
    ResolvedConfig,
    resolve,
)

_SYSTEM = text(
    "select max_output_tokens, max_run_tokens, max_run_cost, max_turns, max_tool_calls, "
    "max_concurrent_runs, max_temperature, max_orchestration_rounds, max_loop_iterations from system_limits where id = 1"
)
_PROJECT = text(
    "select default_llm_configuration_id, default_model_id, temperature, max_output_tokens, "
    "max_run_tokens, "
    "max_run_cost, max_turns, max_tool_calls, max_concurrent_runs "
    "from project_settings where project_id = :p"
)
_AGENT = text(
    "select llm_configuration_id, model_id, temperature, max_output_tokens, max_tokens, max_cost, "
    "max_turns, max_tool_calls, context_tokens, model_context_tokens "
    "from agents where id = :a and project_id = :p and deleted_at is null"
)


def _s(v) -> str | None:
    return None if v is None else str(v)


async def load_ceilings(conn: AsyncConnection) -> Ceilings:
    row = (await conn.execute(_SYSTEM)).first()
    return Ceilings(*row) if row else Ceilings()


async def load_project_layer(conn: AsyncConnection, project_id: UUID) -> Layer:
    r = (await conn.execute(_PROJECT, {"p": project_id})).first()
    if r is None:
        return Layer()
    return Layer(_s(r[0]), r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8])


async def load_agent_layer(conn: AsyncConnection, project_id: UUID, agent_id: UUID) -> tuple[Layer, int | None]:
    """The agent's overrides, and the discovered context capacity of the model it runs on."""
    r = (await conn.execute(_AGENT, {"a": agent_id, "p": project_id})).first()
    if r is None:
        raise NotFoundError("agent not found")  # project-scoped lookup: other projects look the same
    # agents.max_tokens / max_cost are RUN-level limits
    return Layer(_s(r[0]), r[1], r[2], r[3], r[4], r[5], r[6], r[7], context_tokens=r[8]), r[9]


async def load_model_info(conn: AsyncConnection, llm_configuration_id: str | None, context_tokens: int | None) -> ModelInfo:
    if not llm_configuration_id:
        return ModelInfo()
    stmt = text("select provider from llm_configurations where id = :c")
    provider = (await conn.execute(stmt, {"c": UUID(llm_configuration_id)})).scalar_one_or_none()
    return ModelInfo(context_tokens, provider)


async def resolve_agent_config(conn: AsyncConnection, project_id: UUID, agent_id: UUID) -> ResolvedConfig:
    ceilings = await load_ceilings(conn)
    project = await load_project_layer(conn, project_id)
    agent, capacity = await load_agent_layer(conn, project_id, agent_id)
    llm = agent.llm_configuration_id or project.llm_configuration_id
    model = await load_model_info(conn, llm, capacity)
    return resolve(ceilings, project, agent, model)
