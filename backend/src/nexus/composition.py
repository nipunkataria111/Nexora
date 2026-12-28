"""Composition root, outside every layer: builds the API with the implementations that live in nexus.maf, which nexus.api
may not import. Start the API with `uvicorn --factory nexus.composition:create_app`. (The worker builds its own.)"""

from functools import partial

from fastapi import FastAPI

from nexus.api import main as api
from nexus.core.config import Settings, get_settings
from nexus.infrastructure.egress import EgressPolicy
from nexus.maf.mcp_gateway import MafMcpGateway, mcp_limits
from nexus.maf.orchestrations import available_builders
from nexus.maf.workflow_router import MafWorkflowRouter


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    egress = EgressPolicy.from_settings(settings)
    return api.create_app(
        settings,
        egress=egress,
        mcp_gateway=MafMcpGateway(egress, mcp_limits(settings)),
        workflow_builders=available_builders(),
        workflow_router_factory=partial(MafWorkflowRouter.build, request_timeout=settings.egress_total_timeout_seconds),
    )
