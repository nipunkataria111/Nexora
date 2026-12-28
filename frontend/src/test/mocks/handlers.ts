import { http, HttpResponse } from "msw";
import { adminHandlers, resetAdminMockDatabase } from "./adminHandlers";
import { agentsHandlers, resetAgentsMockDatabase } from "./agentsHandlers";
import {
  llmConfigurationsHandlers,
  resetLlmConfigurationsMockDatabase,
} from "./llmConfigurationsHandlers";
import { historyHandlers } from "./historyHandlers";
import { integrationsHandlers, resetIntegrationsMockDatabase } from "./integrationsHandlers";
import { knowledgeHandlers, resetKnowledgeMockDatabase } from "./knowledgeHandlers";
import { authzHandlers, resetMockPersona } from "./authzMocks";
import { API_PREFIX } from "./mockHttp";
import { projectsHandlers, resetProjectsMockDatabase } from "./projectsHandlers";
import { rabbitMqHandlers, resetRabbitMqMockQueue } from "./rabbitMqHandlers";
import { MOCK_RAG_API_KEY, ragHandlers, resetRagMockDatabase } from "./ragHandlers";
import { resetRunsMockDatabase, runsHandlers } from "./runsHandlers";
import { resetSkillsMockDatabase, skillsHandlers } from "./skillsHandlers";
import { resetToolsMockDatabase, toolsHandlers } from "./toolsHandlers";
import { workflowRoutingHandlers } from "./workflowRoutingHandlers";
import { resetWorkflowsMockDatabase, workflowsHandlers } from "./workflowsHandlers";

export function resetMockDatabase(): void {
  resetMockPersona();
  resetAdminMockDatabase();
  resetLlmConfigurationsMockDatabase();
  resetAgentsMockDatabase();
  resetWorkflowsMockDatabase();
  resetProjectsMockDatabase();
  resetRunsMockDatabase();
  resetKnowledgeMockDatabase();
  resetSkillsMockDatabase();
  resetToolsMockDatabase();
  resetIntegrationsMockDatabase();
  resetRagMockDatabase();
  resetRabbitMqMockQueue();
}

export const handlers = [
  ...authzHandlers,
  http.get(`${API_PREFIX}/auth/rag-api-key`, () => HttpResponse.json(MOCK_RAG_API_KEY)),
  ...adminHandlers,
  ...llmConfigurationsHandlers,
  ...agentsHandlers,
  ...workflowsHandlers,
  ...workflowRoutingHandlers,
  ...projectsHandlers,
  // Before runsHandlers: seeded runs answer here, any other run falls through to it.
  ...historyHandlers,
  ...runsHandlers,
  ...knowledgeHandlers,
  ...skillsHandlers,
  ...toolsHandlers,
  ...integrationsHandlers,
  ...ragHandlers,
  ...rabbitMqHandlers,
];
