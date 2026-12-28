import { delay, http, HttpResponse } from "msw";
import { createSeedAgents, toSkillNames, type MockAgent } from "./agentsMockData";
import { lookupMockLlmConfiguration } from "./llmConfigurationsHandlers";
import {
  API_PREFIX,
  conflictProblem,
  notFoundProblem,
  readJsonBody,
  readOptionalNumber,
  readString,
  readStringList,
  validationProblem,
} from "./mockHttp";
import { lookupMockProject } from "./projectsHandlers";

let agents = createSeedAgents();
/** An agent's own copy of a library skill: copy id → the library skill's id. */
let copyBaseIds = new Map<string, string>();

export function resetAgentsMockDatabase(): void {
  agents = createSeedAgents();
  copyBaseIds = new Map();
}

/** For the skills mock: agents (in any project) that use a skill, as is or as their own copy. */
export function listAgentsUsingSkill(skillId: string) {
  return agents
    .filter((agent) => agent.skills.some((id) => id === skillId || copyBaseIds.get(id) === skillId))
    .map((agent) => ({ id: agent.id, name: agent.name }));
}

/** The library skill an agent's skill id stands for (itself unless it is the agent's copy). */
export function resolveMockAgentSkillBase(skillId: string): string {
  return copyBaseIds.get(skillId) ?? skillId;
}

/**
 * As the backend does: an agent's first own copy of a library skill gets an id of its own
 * (`agent-<agentId>-<hash>`), which replaces the library id in the agent's `skills`.
 */
export function ensureMockAgentSkillCopy(agent: MockAgent, skillId: string): string {
  if (copyBaseIds.has(skillId)) return skillId;
  const copyId = `agent-${agent.id}-${crypto.randomUUID().replaceAll("-", "")}`;
  copyBaseIds.set(copyId, skillId);
  agent.skills = agent.skills.map((id) => (id === skillId ? copyId : id));
  return copyId;
}

/** For the skills mock's agent-skill endpoints. */
export function lookupMockAgent(projectId: string, agentId: string): MockAgent | null {
  return findAgent(projectId, agentId);
}

function findAgent(projectId: unknown, agentId: unknown): MockAgent | null {
  return (
    agents.find((candidate) => candidate.projectId === projectId && candidate.id === agentId) ??
    null
  );
}

/** `Create/UpdateAgentRequest` → stored fields (limits fall back to the current values). */
/**
 * `AgentResponse`: the stored agent plus `skillNames`. As the backend sends it, an agent's own
 * copy is listed under the library skill's id there, not a name.
 */
function toAgentResponse(agent: MockAgent) {
  return {
    ...agent,
    skillNames: agent.skills.map((id) => copyBaseIds.get(id) ?? toSkillNames([id])[0]),
  };
}

function readAgentFields(body: Record<string, unknown>, existingAgent: MockAgent | null) {
  return {
    name: readString(body, "name"),
    description: readString(body, "description"),
    status: readString(body, "status") || existingAgent?.status || "Active",
    scope: existingAgent?.scope ?? "Project",
    modelId: readString(body, "modelId"),
    llmId: readString(body, "llmId"),
    instructions: readString(body, "instructions"),
    skills: readStringList(body, "skills"),
    maxTokens: readOptionalNumber(body, "maxTokens") ?? existingAgent?.maxTokens ?? 64_000,
    maxCost: readOptionalNumber(body, "maxCost") ?? existingAgent?.maxCost ?? 5,
    maxTurns: readOptionalNumber(body, "maxTurns") ?? existingAgent?.maxTurns ?? 20,
    maxToolCalls: readOptionalNumber(body, "maxToolCalls") ?? existingAgent?.maxToolCalls ?? 40,
    // Assumed backend behaviour: a request without `tools` keeps the current ones.
    tools: Array.isArray(body.tools) ? readStringList(body, "tools") : (existingAgent?.tools ?? []),
  };
}

function validateAgent(
  projectId: string,
  fields: ReturnType<typeof readAgentFields>,
  agentId: string | null,
) {
  const fieldErrors: Record<string, string> = {};
  if (!fields.name) fieldErrors.name = "Name is required.";
  else if (
    agents.some(
      (candidate) =>
        candidate.projectId === projectId &&
        candidate.id !== agentId &&
        candidate.name.toLowerCase() === fields.name.toLowerCase(),
    )
  ) {
    fieldErrors.name = "An agent with this name already exists.";
  }
  // Assumed backend behaviour: drafts only need a name; anything else needs a model and connection.
  if (fields.status === "Draft") return fieldErrors;
  if (!fields.modelId) fieldErrors.modelId = "Model is required.";
  if (!fields.llmId || !lookupMockLlmConfiguration(fields.llmId)) {
    fieldErrors.llmId = "Choose an LLM configuration.";
  }
  return fieldErrors;
}

const COLLECTION = `${API_PREFIX}/projects/:projectId/agents`;
const RESOURCE = `${COLLECTION}/:agentId`;

export const agentsHandlers = [
  http.get(COLLECTION, async ({ params }) => {
    if (!lookupMockProject(String(params.projectId))) return notFoundProblem();
    await delay(150);
    return HttpResponse.json(
      agents.filter((agent) => agent.projectId === params.projectId).map(toAgentResponse),
    );
  }),

  http.get(RESOURCE, async ({ params }) => {
    await delay(120);
    const agent = findAgent(params.projectId, params.agentId);
    return agent ? HttpResponse.json(toAgentResponse(agent)) : notFoundProblem();
  }),

  http.post(COLLECTION, async ({ params, request }) => {
    const projectId = String(params.projectId);
    if (!lookupMockProject(projectId)) return notFoundProblem();
    const body = await readJsonBody(request);
    const id = readString(body, "id");
    const fields = readAgentFields(body, null);
    const fieldErrors = validateAgent(projectId, fields, null);
    if (!id) fieldErrors.id = "Id is required.";
    if (Object.keys(fieldErrors).length > 0) return validationProblem(fieldErrors);
    if (findAgent(projectId, id)) return conflictProblem("An agent with this id already exists.");
    await delay(300);
    const createdAgent: MockAgent = { id, projectId, ...fields };
    agents = [...agents, createdAgent];
    return HttpResponse.json(toAgentResponse(createdAgent));
  }),

  http.put(RESOURCE, async ({ params, request }) => {
    const existingAgent = findAgent(params.projectId, params.agentId);
    if (!existingAgent) return notFoundProblem();
    const fields = readAgentFields(await readJsonBody(request), existingAgent);
    const fieldErrors = validateAgent(existingAgent.projectId, fields, existingAgent.id);
    if (Object.keys(fieldErrors).length > 0) return validationProblem(fieldErrors);
    await delay(300);
    const updatedAgent: MockAgent = { ...existingAgent, ...fields };
    agents = agents.map((candidate) => (candidate === existingAgent ? updatedAgent : candidate));
    return HttpResponse.json(toAgentResponse(updatedAgent));
  }),

  http.delete(RESOURCE, async ({ params }) => {
    const agent = findAgent(params.projectId, params.agentId);
    if (!agent) return notFoundProblem();
    await delay(200);
    agents = agents.filter((candidate) => candidate !== agent);
    return new HttpResponse(null, { status: 200 });
  }),
];
