"""`python -m nexus.worker` - run one worker process. Scale by starting more processes.

First SIGTERM/SIGINT: finish the current job, then exit. Second signal: stop immediately (the job is handed back and
resumes from its last checkpoint on another worker). Refuses to start without the shared keyring
that checkpoint signing keys are derived from (CREDENTIAL_ENCRYPTION_KEYS)."""

import asyncio
import os
import signal
import socket
import sys
import uuid

import structlog
from sqlalchemy.ext.asyncio import create_async_engine

from nexus.bootstrap import default_secret_store
from nexus.core.config import get_settings
from nexus.core.logging import configure_logging
from nexus.infrastructure.db.safety import verify_settings
from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.observability import build_tracer
from nexus.infrastructure.secrets.crypto import cipher_from_settings
from nexus.maf.checkpoint_keys import CheckpointKeyUnavailableError, load_checkpoint_keyring
from nexus.maf.clients import ProviderClients
from nexus.maf.mcp_gateway import MafMcpGateway, mcp_limits
from nexus.worker.executor import RunExecutor
from nexus.worker.service import WorkerService

log = structlog.get_logger()


async def main() -> int:
    s = get_settings()
    configure_logging(s.log_level)
    verify_settings(s)
    secrets = default_secret_store(s)
    try:
        keys = await load_checkpoint_keyring(s, secrets)
    except CheckpointKeyUnavailableError:
        msg = "refusing to start: the checkpoint signing key is not configured; set CREDENTIAL_ENCRYPTION_KEYS"
        print(msg, file=sys.stderr)
        return 2
    pool = max(5, s.worker_concurrency * 2)
    engine = create_async_engine(s.database_url("postgresql+asyncpg"), pool_pre_ping=True, pool_size=pool, max_overflow=pool)
    egress = EgressPolicy.from_settings(s)
    owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"  # unique across hosts and restarts
    clients = ProviderClients(engine, cipher_from_settings(s), egress, request_timeout=s.egress_total_timeout_seconds)
    tracer = build_tracer(s)  # never raises; NOOP when disabled or misconfigured
    mcp = MafMcpGateway(egress, mcp_limits(s))  # one per process: it holds the per-connection concurrency limit
    service = WorkerService(engine, s, RunExecutor(engine, s, secrets, egress, clients, owner, tracer=tracer, mcp=mcp))
    stop = asyncio.Event()
    task = asyncio.create_task(service.run_forever(stop))
    loop = asyncio.get_running_loop()

    def on_signal() -> None:
        if stop.is_set():
            task.cancel()  # second signal: hurry up
        stop.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, on_signal)
        except NotImplementedError:  # Windows event loops cannot register signal handlers on the loop
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(on_signal))
    log.info("worker_started", worker_id=owner, queue=s.worker_queue, concurrency=s.worker_concurrency, **keys.describe())
    try:
        await task
    except asyncio.CancelledError:
        pass
    finally:
        # pending observations are exported before exit; off the event loop, bounded by LANGFUSE_TIMEOUT_SECONDS
        await asyncio.to_thread(tracer.shutdown)
        await engine.dispose()
    log.info("worker_stopped", worker_id=owner)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
