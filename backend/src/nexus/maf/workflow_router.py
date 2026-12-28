"""The model behind Auto mode, as a Microsoft Agent Framework agent.

It is a plain `Agent` with no tools, skills or history: one question, one answer. The chat client is built exactly as a run's
clients are (`ProviderClients`: credential from the database, egress-pinned transport, scrubbed provider errors), and the call
uses the resolved limits of the agent configuration it borrows. It is not part of a run, so it is counted in no run budget.
"""

from uuid import NAMESPACE_URL, UUID, uuid5

from agent_framework import Agent

from nexus.application.ports import CredentialCipher
from nexus.application.workflow_routing_service import ModelReply, RouterModelError
from nexus.domain.config_resolution import ResolvedConfig
from nexus.domain.llm_providers import runtime_options
from nexus.infrastructure.egress import EgressPolicy
from nexus.maf.agents import AgentSpec
from nexus.maf.clients import ProviderClients
from nexus.maf.middleware import RunFailureState
from nexus.maf.workflow import RunTerminatedError

ROUTER_NAME = "workflow_router"
_ROUTER_ID = uuid5(NAMESPACE_URL, "urn:nexus:workflow-router")


class MafWorkflowRouter:
    """Implements `workflow_routing_service.RouterModel`."""

    def __init__(self, clients: ProviderClients) -> None:
        self._clients = clients

    @classmethod
    def build(cls, engine, cipher: CredentialCipher, egress: EgressPolicy, *, request_timeout: float) -> "MafWorkflowRouter":
        return cls(ProviderClients(engine, cipher, egress, request_timeout=request_timeout))

    async def complete(self, config: ResolvedConfig, *, project_id: UUID, instructions: str, prompt: str) -> ModelReply:
        state = RunFailureState()  # the transport records the scrubbed code of a provider error here
        spec = AgentSpec(_ROUTER_ID, project_id, ROUTER_NAME, instructions, config)
        try:
            client_of = await self._clients.prepare([spec], state)
            agent = Agent(
                client=client_of(spec),
                instructions=instructions,
                name=ROUTER_NAME,
                default_options={
                    "model": config.model_id,
                    "temperature": float(config.temperature),
                    "max_tokens": config.max_output_tokens,
                    **runtime_options(config.provider, context_tokens=config.context_tokens),
                },
            )
            response = await agent.run(prompt)
        except RunTerminatedError as error:
            raise RouterModelError(state.code or error.failure_code) from None
        except Exception:  # noqa: BLE001 - provider SDK errors: only the scrubbed code leaves this module
            raise RouterModelError(state.code or "llm.call_failed") from None
        usage = response.usage_details or {}
        return ModelReply(response.text, usage.get("input_token_count"), usage.get("output_token_count"))
