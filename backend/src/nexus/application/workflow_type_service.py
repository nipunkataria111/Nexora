"""The workflow types the screens offer: the domain registry, with the current system ceilings of their limits and whether
the installed agent framework provides each type's builder (decided by the composition root, which may import it)."""

from collections.abc import Iterable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import config_service
from nexus.domain.workflow_types import LOOP_CEILING, ORCHESTRATION_CEILING, WORKFLOW_TYPES


async def list_types(conn: AsyncConnection, available_builders: Iterable[str]) -> list[dict[str, Any]]:
    c = await config_service.load_ceilings(conn)
    ceilings = {ORCHESTRATION_CEILING: c.max_orchestration_rounds, LOOP_CEILING: c.max_loop_iterations}
    builders = set(available_builders)
    return [t.as_dict(ceilings, t.builder in builders) for t in WORKFLOW_TYPES]
