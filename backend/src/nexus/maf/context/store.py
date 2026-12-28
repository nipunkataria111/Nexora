"""The OutputStore of one run, in Postgres. The original is committed BEFORE its handoff, in its own transaction, so a handoff
failure never loses it (the missing handoff is created the next time it is looked up)."""

from collections.abc import Sequence
from typing import Any
from uuid import UUID, uuid5

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application import agent_output_service as outputs
from nexus.maf.context import contract
from nexus.maf.context.engine import SourceOutput
from nexus.maf.context.handoff import SCHEMA_VERSION, content_hash, describe

log = structlog.get_logger()
# the structured handoff is the one selection every consumer of a version shares
CONTRACT_KEY = content_hash(f"handoff-contract:{contract.HANDOFF_VERSION}")


class RunOutputStore:
    def __init__(self, engine: AsyncEngine, run_id: UUID, project_id: UUID, workflow_id: UUID, attempt: int) -> None:
        self._e, self._run, self._project, self._workflow, self._attempt = engine, run_id, project_id, workflow_id, attempt

    async def record(self, step_key: str, agent_id: str, content: str) -> dict[str, Any]:
        output_id = uuid5(self._run, f"{step_key}:{agent_id}")  # one logical output per source; reruns add versions
        digest = content_hash(content)
        async with self._e.begin() as c:
            version_id = await outputs.add_version(
                c,
                run_id=self._run,
                project_id=self._project,
                workflow_id=self._workflow,
                output_id=output_id,
                step_key=step_key,
                agent_id=UUID(agent_id),
                run_attempt=self._attempt,
                content=content,
                content_hash=digest,
            )
        handoff_id = None
        try:
            async with self._e.begin() as c:
                handoff_id = await outputs.add_handoff(c, self._run, self._project, version_id, describe(content).as_dict())
        except Exception as e:  # noqa: BLE001 - the original is committed; `handoffs` creates this later
            log.warning("handoff_not_recorded", run_id=str(self._run), step_key=step_key, error_type=type(e).__name__)
        try:
            built = contract.build(
                content, source_step_id=step_key, source_output_id=str(output_id), source_output_version=str(version_id)
            )
            await self.keep_selection(
                str(version_id), CONTRACT_KEY, step_key, "accepted", built, {"method": built["metadata"]["method"]}
            )
        except Exception as e:  # noqa: BLE001 - rebuilt from the original when a consumer needs it
            log.warning("structured_handoff_not_recorded", run_id=str(self._run), step_key=step_key, error_type=type(e).__name__)
        return {
            "output_id": str(output_id),
            "output_version_id": str(version_id),
            "handoff_id": None if handoff_id is None else str(handoff_id),
            "content_hash": digest,
            "source_step_id": step_key,
            "source_agent_id": agent_id,
        }

    async def handoffs(self, output_version_ids: Sequence[str]) -> list[dict[str, Any]]:
        ids = [UUID(i) for i in output_version_ids]
        async with self._e.begin() as c:
            missing = await outputs.versions_without_handoff(c, self._run, self._project, ids, SCHEMA_VERSION)
            for version_id, content in missing:
                await outputs.add_handoff(c, self._run, self._project, version_id, describe(content).as_dict())
            return await outputs.handoffs(c, self._run, self._project, ids, SCHEMA_VERSION)

    async def sources(self, output_version_ids: Sequence[str]) -> list[SourceOutput]:
        ids = [UUID(i) for i in output_version_ids]
        async with self._e.connect() as c:
            rows = {r.id: r for r in await outputs.original_versions(c, self._run, self._project, ids)}
            found = []
            for i in ids:
                if (r := rows.get(i)) is None or content_hash(r.content) != r.content_hash:
                    return []  # an original that is missing or altered is never used
                stored = await outputs.cached_selection(c, self._run, self._project, i, CONTRACT_KEY)
                found.append(SourceOutput(str(i), r.content, r.step_key, None if stored is None else stored["selection"]))
        return found

    async def cached_selection(self, output_version_id: str, cache_key: str) -> dict[str, Any] | None:
        async with self._e.connect() as c:
            return await outputs.cached_selection(c, self._run, self._project, UUID(output_version_id), cache_key)

    async def keep_selection(
        self, output_version_id: str, cache_key: str, step_key: str, status: str, selection: dict, metrics: dict
    ) -> None:
        async with self._e.begin() as c:
            await outputs.keep_selection(
                c, self._run, self._project, UUID(output_version_id), cache_key, step_key, status, selection, metrics
            )
