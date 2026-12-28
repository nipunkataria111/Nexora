"""S-2: cross-process checkpoint restore with HMAC. Run: uv run python spikes/s02/run.py
Creates throw-away rows in the approved DB (guarded) and deletes them at the end."""
import asyncio
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import wf  # noqa: E402
import structlog  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from nexus.core.config import get_settings  # noqa: E402
from nexus.infrastructure.db.safety import verify_target  # noqa: E402
from nexus.maf.checkpoint_keys import CheckpointContext, CheckpointKeyring  # noqa: E402
from nexus.maf.checkpoints import (  # noqa: E402
    CheckpointIntegrityError,
    CheckpointKeyUnavailableError,
    PostgresCheckpointStorage,
)

structlog.configure(logger_factory=structlog.PrintLoggerFactory(sys.stderr))  # stdout carries only the JSON report
S = get_settings()
verify_target(S.database_host, S.database_port, S.database_name, S.database_user)
ENGINE = create_async_engine(S.database_url("postgresql+asyncpg"))


async def storage(run_id: uuid.UUID, key: bytes) -> PostgresCheckpointStorage:
    async with ENGINE.connect() as c:
        row = (await c.execute(text("select project_id, workflow_id, initiated_by from runs where id = :i"), {"i": run_id})).one()
    ctx = CheckpointContext(run_id, *row)
    return PostgresCheckpointStorage(
        ENGINE, ctx, CheckpointKeyring([("s02", key)]), max_bytes=1_000_000, allowed_types=wf.ALLOWED
    )


async def setup() -> dict:
    ids = {k: str(uuid.uuid4()) for k in ("user", "project", "workflow", "version", "run")}
    async with ENGINE.begin() as c:
        await c.execute(text("insert into users (id, display_name) values (:user, 'spike')"), ids)
        await c.execute(text("insert into projects (id, name) values (:project, :n)"), {**ids, "n": "spike-" + ids["project"]})
        await c.execute(text("insert into workflows (id, project_id, name) values (:workflow, :project, 'w')"), ids)
        await c.execute(text("insert into workflow_versions (id, workflow_id, project_id, version, definition, definition_sha256)"
                             " values (:version, :workflow, :project, 1, '{}', repeat('a',64))"), ids)
        await c.execute(text("insert into runs (id, project_id, workflow_id, workflow_version_id, initiated_by, principal_kind,"
                             " instruction, budget, config_snapshot, config_snapshot_sha256) values (:run, :project, :workflow,"
                             " :version, :user, 'user', 'i', '{}', '{}', repeat('a',64))"), ids)
    return ids


async def cleanup(ids: dict) -> None:
    async with ENGINE.begin() as c:
        await c.execute(text("delete from runs where id = :run"), ids)
        await c.execute(text("delete from workflows where id = :workflow"), ids)  # cascades versions
        await c.execute(text("delete from projects where id = :project"), ids)
        await c.execute(text("delete from users where id = :user"), ids)


async def process_a(run_id: str, key: bytes) -> None:
    st = await storage(uuid.UUID(run_id), key)
    res = await wf.build(st).run("topicX")
    reqs = res.get_request_info_events()
    print(json.dumps({"state": str(res.get_final_state()), "pending": [r.request_id for r in reqs]}))


async def process_b(run_id: str, key: bytes, request_id: str) -> None:
    st = await storage(uuid.UUID(run_id), key)
    latest = await st.get_latest(workflow_name=wf.NAME)
    res = await wf.build(st).run(responses={request_id: wf.Answer("a")}, checkpoint_id=latest.checkpoint_id,
                                 checkpoint_storage=st)
    print(json.dumps({"state": str(res.get_final_state()), "outputs": res.get_outputs(),
                      "restored_checkpoint_pending": len(latest.pending_request_info_events)}))


def child(mode: str, run_id: str, key: bytes, extra: str = "") -> dict:
    env = {**os.environ, "S02_KEY": key.hex()}
    out = subprocess.run([sys.executable, __file__, mode, run_id, extra], env=env, capture_output=True, text=True)  # noqa: S603
    if out.returncode:
        raise RuntimeError(out.stderr[-1500:])
    return json.loads(out.stdout.strip().splitlines()[-1])


async def main() -> None:
    key = os.urandom(32)
    ids = await setup()
    report: dict = {}
    try:
        a = child("a", ids["run"], key)
        report["process_A"] = a
        async with ENGINE.connect() as c:
            report["checkpoints_in_db"] = (await c.execute(text(
                "select count(*), bool_or(has_pending_requests), max(size_bytes) from run_checkpoints where run_id=:run"), ids)).one()._asdict() if False else list((await c.execute(text(
                "select count(*), bool_or(has_pending_requests), max(size_bytes) from run_checkpoints where run_id=:run"), ids)).one())
        report["process_B_restore"] = child("b", ids["run"], key, a["pending"][0])
        # tamper test: flip a byte of the newest payload, load must fail BEFORE deserialisation
        async with ENGINE.begin() as c:
            await c.execute(text("update run_checkpoints set payload = overlay(payload placing '\\x58'::bytea from 10 for 1) "
                                 "where run_id = :run"), ids)
        try:
            await (await storage(uuid.UUID(ids["run"]), key)).get_latest(workflow_name=wf.NAME)
            report["tamper"] = "NOT DETECTED"
        except CheckpointIntegrityError as e:
            report["tamper"] = f"rejected: {e.code}"
        try:
            await (await storage(uuid.UUID(ids["run"]), os.urandom(32))).get_latest(workflow_name=wf.NAME)
            report["wrong_key"] = "NOT DETECTED"
        except CheckpointKeyUnavailableError:
            report["wrong_key"] = "rejected"
    finally:
        await cleanup(ids)
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        k = bytes.fromhex(os.environ["S02_KEY"])
        asyncio.run(process_a(sys.argv[2], k) if sys.argv[1] == "a" else process_b(sys.argv[2], k, sys.argv[3]))
    else:
        asyncio.run(main())
