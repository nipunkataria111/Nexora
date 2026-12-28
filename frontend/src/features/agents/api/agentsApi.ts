import { apiRequest } from "../../../api/apiClient";
import { fetchAllItems } from "../../../api/pagination";
import { withFieldErrorNames } from "../../../api/remapFieldErrors";
import { toLibrarySkillId } from "../../../api/skillIds";
import { fetchVersioned, updateVersioned } from "../../../api/versioned";
import { AppError, toAppError } from "../../../errors";
import { readBackendEnum } from "../../../api/backendEnums";
import { asArray, asString, isObject } from "../../../utils/guards";
import { readOptionalNumber } from "../../llmConfigurations";
import {
  fetchSkills,
  normalizeSkillDetail,
  type SkillDetail,
  type SkillSummary,
} from "../../skills";
import { toFormSkillId } from "../agentSkillReferences";
import {
  AGENT_STATUSES,
  type AgentDetail,
  type AgentFormValues,
  type AgentSkillReference,
  type AgentStatus,
  type AgentSummary,
} from "../types";

/**
 * Agents live inside a project (`/projects/{projectId}/agents`). An agent's skills and tools are
 * attached through their own endpoints (`…/agents/{agentId}/skills` and `…/tools`).
 */
function agentsPath(projectId: string, agentId?: string): string {
  const collectionPath = `/projects/${encodeURIComponent(projectId)}/agents`;
  return agentId ? `${collectionPath}/${encodeURIComponent(agentId)}` : collectionPath;
}

function agentSkillsPath(projectId: string, agentId: string, skillId?: string): string {
  const collectionPath = `${agentsPath(projectId, agentId)}/skills`;
  return skillId ? `${collectionPath}/${encodeURIComponent(skillId)}` : collectionPath;
}

function agentToolsPath(projectId: string, agentId: string, toolId?: string): string {
  const collectionPath = `${agentsPath(projectId, agentId)}/tools`;
  return toolId ? `${collectionPath}/${encodeURIComponent(toolId)}` : collectionPath;
}

/** Backend request field → form field, so validation errors land on the right input. */
const FORM_FIELD_NAMES = {
  modelId: "modelName",
  llmConfigurationId: "llmConfigurationId",
  maxOutputTokens: "maxTokens",
  maxTokens: "maxRunTokens",
  maxCost: "maxRunCost",
  maxTurns: "maxTurns",
  maxToolCalls: "maxToolCalls",
  contextTokens: "contextTokens",
  temperature: "temperature",
} as const;

function requireRecord(payload: unknown): Record<string, unknown> {
  if (!isObject(payload) || !asString(payload.id)) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid agent from the server.");
  }
  return payload;
}

/** `{ items: [{ skillId, scope, name }] }`, the skills attached to one agent. */
async function fetchAttachedSkills(
  projectId: string,
  agentId: string,
): Promise<Record<string, unknown>[]> {
  const payload = await apiRequest(agentSkillsPath(projectId, agentId));
  return (isObject(payload) ? asArray(payload.items) : []).filter(isObject);
}

async function fetchAgentToolIds(projectId: string, agentId: string): Promise<string[]> {
  const payload = await apiRequest(agentToolsPath(projectId, agentId));
  return (isObject(payload) ? asArray(payload.toolIds) : [])
    .map((toolId) => asString(toolId))
    .filter(Boolean);
}

/**
 * The agent's own copy of a library skill (`scope: "agent_copy"`) doesn't say which skill it was
 * copied from, so the original is the library skill with the same name.
 */
export function toSkillReference(
  attached: Record<string, unknown>,
  library: readonly Pick<SkillSummary, "id" | "name">[],
): AgentSkillReference {
  const id = toLibrarySkillId(asString(attached.skillId));
  const name = asString(attached.name);
  const preload = attached.preload === true;
  if (attached.scope !== "agent_copy") {
    return { id, baseSkillId: id, name, isAgentSpecificCopy: false, preload };
  }
  const original = library.find((skill) => skill.name === name);
  return { id, baseSkillId: original?.id ?? "", name, isAgentSpecificCopy: true, preload };
}

async function fetchSkillReferences(
  projectId: string,
  agentId: string,
  readLibrary: () => Promise<SkillSummary[]>,
): Promise<AgentSkillReference[]> {
  const attached = await fetchAttachedSkills(projectId, agentId);
  const hasCopy = attached.some((skill) => skill.scope === "agent_copy");
  const library = hasCopy ? await readLibrary() : [];
  return attached.map((skill) => toSkillReference(skill, library));
}

/** The library is read at most once, and only if needed; without access, copies keep no original. */
function lazyLibrary(): () => Promise<SkillSummary[]> {
  let library: Promise<SkillSummary[]> | null = null;
  return () => (library ??= fetchSkills().catch(() => []));
}

export function normalizeAgentSummary(
  payload: unknown,
  skills: AgentSkillReference[] = [],
): AgentSummary {
  const record = requireRecord(payload);
  // The backend knows "active" and "inactive"; an inactive agent shows as paused.
  const status = asString(record.status);
  return {
    id: asString(record.id),
    name: asString(record.name),
    description: asString(record.description),
    status: status === "inactive" ? "paused" : readBackendEnum(status, AGENT_STATUSES),
    modelName: asString(record.modelId),
    skills,
  };
}

export function normalizeAgentDetail(
  payload: unknown,
  skills: AgentSkillReference[] = [],
  toolIds: string[] = [],
): AgentDetail {
  const record = requireRecord(payload);
  return {
    ...normalizeAgentSummary(record, skills),
    // Every agent belongs to a project on this backend.
    scope: "project",
    llmConfigurationId: asString(record.llmConfigurationId),
    skillCopy: null,
    backendSettings: {
      instructions: asString(record.instructions),
      // The form's "response limit" is the backend's per-response output limit.
      maxTokens: readOptionalNumber(record.maxOutputTokens),
      maxRunTokens: readOptionalNumber(record.maxTokens),
      contextTokens: readOptionalNumber(record.contextTokens),
      temperature: readOptionalNumber(record.temperature),
      generationOptions: isObject(record.generationOptions) ? record.generationOptions : {},
      maxCost: readOptionalNumber(record.maxCost),
      maxTurns: readOptionalNumber(record.maxTurns),
      maxToolCalls: readOptionalNumber(record.maxToolCalls),
    },
    toolIds,
    runtimeWarnings: asArray(record.warnings)
      .map((warning) => asString(warning))
      .filter(Boolean),
  };
}

/** A draft or paused agent is "inactive" on the backend. */
function toBackendStatus(status: AgentStatus): "active" | "inactive" {
  return status === "active" ? "active" : "inactive";
}

/** A number the person typed, as the backend takes it: blank is "not set" (null). */
function readTypedNumber(typedText: string): number | null {
  const trimmedText = typedText.trim();
  return trimmedText === "" ? null : Number(trimmedText);
}

/**
 * The fields the form edits, as `POST` and `PATCH …/agents` take them. Every limit is what the
 * person typed (blank = not set): none is filled in from the code. The backend refuses a value
 * above the system limits, and an agent without every limit cannot run.
 */
export function buildAgentPayload(
  formValues: AgentFormValues,
  status: AgentStatus,
  { existingGenerationOptions = {} }: { existingGenerationOptions?: Record<string, unknown> } = {},
) {
  const modelId = formValues.modelName.trim();
  // Other stored options are kept; the form only edits top_p.
  const generationOptions: Record<string, unknown> = { ...existingGenerationOptions };
  if (formValues.topP.trim() === "") delete generationOptions.top_p;
  else generationOptions.top_p = Number(formValues.topP);
  return {
    name: formValues.name.trim(),
    description: formValues.description.trim(),
    instructions: formValues.instructions.trim(),
    status: toBackendStatus(status),
    llmConfigurationId: formValues.llmConfigurationId || null,
    modelId: modelId || null,
    maxOutputTokens: readTypedNumber(formValues.maxTokens),
    maxTokens: readTypedNumber(formValues.maxRunTokens),
    maxCost: readTypedNumber(formValues.maxRunCost),
    maxTurns: readTypedNumber(formValues.maxTurns),
    maxToolCalls: readTypedNumber(formValues.maxToolCalls),
    temperature: readTypedNumber(formValues.temperature),
    contextTokens: readTypedNumber(formValues.contextTokens),
    generationOptions,
  };
}

/**
 * The skill ids the agent should have. The form edits the primary (first) skill; the agent's own
 * copy of the chosen one is kept unless the library's version was chosen instead.
 */
export function selectSkillIds(
  formValues: AgentFormValues,
  existingSkills: readonly AgentSkillReference[] = [],
  useLibrarySkill = false,
): string[] {
  const [primary, ...others] = existingSkills;
  const keepsPrimary = primary && toFormSkillId(primary) === formValues.skillId && !useLibrarySkill;
  const primaryId = keepsPrimary ? primary.id : formValues.skillId;
  const otherIds = others
    .filter((skill) => toFormSkillId(skill) !== formValues.skillId)
    .map((skill) => skill.id)
    .filter((skillId) => skillId !== formValues.skillId);
  return primaryId ? [primaryId, ...otherIds] : otherIds;
}

async function attachSkill(projectId: string, agentId: string, skillId: string): Promise<void> {
  try {
    await apiRequest(agentSkillsPath(projectId, agentId), { method: "PUT", body: { skillId } });
  } catch (thrownError) {
    if (toAppError(thrownError).code !== "NOT_FOUND") throw thrownError;
    const message = "Only active skills can be added. Publish the skill, then try again.";
    throw new AppError("VALIDATION_ERROR", message, thrownError, { skillId: message });
  }
}

/** Changes only whether one attached skill is preloaded; a pinned version stays pinned. */
export async function updateAgentSkillPreload(
  projectId: string,
  agentId: string,
  skillId: string,
  preload: boolean,
): Promise<void> {
  await apiRequest(agentSkillsPath(projectId, agentId, skillId), {
    method: "PATCH",
    body: { preload },
  });
}

/** Makes the agent's attached skills and tools exactly the ones listed. */
async function syncAttachments(
  projectId: string,
  agentId: string,
  skillIds: readonly string[],
  toolIds: readonly string[],
): Promise<void> {
  const [attached, heldToolIds] = await Promise.all([
    fetchAttachedSkills(projectId, agentId),
    fetchAgentToolIds(projectId, agentId),
  ]);
  const heldSkillIds = attached.map((skill) => toLibrarySkillId(asString(skill.skillId)));
  for (const skillId of skillIds.filter((wanted) => !heldSkillIds.includes(wanted))) {
    await attachSkill(projectId, agentId, skillId);
  }
  for (const skillId of heldSkillIds.filter((held) => !skillIds.includes(held))) {
    await apiRequest(agentSkillsPath(projectId, agentId, skillId), { method: "DELETE" });
  }
  for (const toolId of toolIds.filter((wanted) => !heldToolIds.includes(wanted))) {
    await apiRequest(agentToolsPath(projectId, agentId, toolId), { method: "PUT" });
  }
  for (const toolId of heldToolIds.filter((held) => !toolIds.includes(held))) {
    await apiRequest(agentToolsPath(projectId, agentId, toolId), { method: "DELETE" });
  }
}

export async function fetchAgents(projectId: string): Promise<AgentSummary[]> {
  const agents = (await fetchAllItems(agentsPath(projectId))).map(requireRecord);
  const readLibrary = lazyLibrary();
  // The list leaves skills out, so they are read for each agent.
  return Promise.all(
    agents.map(async (agent) =>
      normalizeAgentSummary(
        agent,
        await fetchSkillReferences(projectId, asString(agent.id), readLibrary),
      ),
    ),
  );
}

export async function fetchAgentDetail(projectId: string, agentId: string): Promise<AgentDetail> {
  const [agent, skills, toolIds] = await Promise.all([
    apiRequest(agentsPath(projectId, agentId)),
    fetchSkillReferences(projectId, agentId, lazyLibrary()),
    fetchAgentToolIds(projectId, agentId),
  ]);
  return normalizeAgentDetail(agent, skills, toolIds);
}

export async function createAgent(
  projectId: string,
  formValues: AgentFormValues,
  status: AgentStatus,
): Promise<AgentDetail> {
  const payload = await withFieldErrorNames(
    apiRequest(agentsPath(projectId), {
      method: "POST",
      body: buildAgentPayload(formValues, status),
      timeoutMs: 60_000,
    }),
    FORM_FIELD_NAMES,
  );
  const agentId = asString(requireRecord(payload).id);
  try {
    await syncAttachments(projectId, agentId, selectSkillIds(formValues), formValues.toolIds);
  } catch (attachError) {
    // It is one save on screen: a half-created agent isn't left behind.
    await deleteAgent(projectId, agentId).catch(() => undefined);
    throw attachError;
  }
  return fetchAgentDetail(projectId, agentId);
}

export async function updateAgent(
  projectId: string,
  existingAgent: AgentDetail,
  formValues: AgentFormValues,
  status: AgentStatus,
  { useLibrarySkill = false }: { useLibrarySkill?: boolean } = {},
): Promise<AgentDetail> {
  await withFieldErrorNames(
    updateVersioned(
      agentsPath(projectId, existingAgent.id),
      buildAgentPayload(formValues, status, {
        existingGenerationOptions: existingAgent.backendSettings.generationOptions,
      }),
    ),
    FORM_FIELD_NAMES,
  );
  await syncAttachments(
    projectId,
    existingAgent.id,
    selectSkillIds(formValues, existingAgent.skills, useLibrarySkill),
    formValues.toolIds,
  );
  return fetchAgentDetail(projectId, existingAgent.id);
}

export async function updateAgentStatus(
  projectId: string,
  agent: AgentDetail,
  status: AgentStatus,
): Promise<AgentDetail> {
  const path = agentsPath(projectId, agent.id);
  const { version } = await fetchVersioned(path);
  await updateVersioned(path, { status: toBackendStatus(status) }, { version });
  return fetchAgentDetail(projectId, agent.id);
}

/** One skill as this agent uses it (`{ skillId, name, status, effectiveVersion, body }`). */
export async function fetchAgentSkill(
  projectId: string,
  agentId: string,
  skillId: string,
): Promise<SkillDetail> {
  const payload = await apiRequest(agentSkillsPath(projectId, agentId, skillId));
  const skill = isObject(payload) ? payload : {};
  return normalizeSkillDetail({
    ...skill,
    id: skillId,
    version: String(skill.effectiveVersion ?? ""),
    reviewed: skill.effectiveReviewed === true,
  });
}

/** The skills as this agent uses them (its own copy where it has one). */
export async function fetchAgentSkills(projectId: string, agentId: string): Promise<SkillDetail[]> {
  const attached = await fetchAttachedSkills(projectId, agentId);
  return Promise.all(
    attached.map((skill) =>
      fetchAgentSkill(projectId, agentId, toLibrarySkillId(asString(skill.skillId))),
    ),
  );
}

export async function deleteAgent(projectId: string, agentId: string): Promise<void> {
  await apiRequest(agentsPath(projectId, agentId), { method: "DELETE" });
}

/** An LLM configuration as agent authors see it (no credential, no admin fields). */
export interface AgentLlmOption {
  id: string;
  name: string;
  providerKey: string;
  providerName: string;
  endpointHost: string;
  /** The provider uses the agent's context budget as its runtime window (Ollama). */
  requiresContextBudget: boolean;
}

/** A model the provider offers. */
export interface AgentModel {
  id: string;
  name: string;
  /** Null when the provider's listing doesn't report it (it may still be discovered per model). */
  contextTokens: number | null;
}

/** The runtime values a new agent gets; the backend owns them. */
export interface AgentDefaults {
  maxOutputTokens: number | null;
  maxTokens: number | null;
  maxCost: number | null;
  maxTurns: number | null;
  maxToolCalls: number | null;
  temperature: number | null;
}

function llmOptionsPath(projectId: string, suffix = ""): string {
  return `/projects/${encodeURIComponent(projectId)}/llm-options${suffix}`;
}

/** Calls that reach the model provider may take longer than ordinary requests. */
const PROVIDER_TIMEOUT_MS = 45_000;

export function normalizeAgentLlmOption(payload: unknown): AgentLlmOption | null {
  if (!isObject(payload) || !asString(payload.id)) return null;
  return {
    id: asString(payload.id),
    name: asString(payload.name),
    providerKey: asString(payload.provider),
    providerName: asString(payload.providerDisplayName) || asString(payload.provider),
    endpointHost: asString(payload.endpointHost),
    requiresContextBudget: payload.requiresContextBudget === true,
  };
}

/** Read with the project permission `agent:read`, so agent authors need no system LLM permission. */
export async function fetchAgentLlmOptions(projectId: string): Promise<AgentLlmOption[]> {
  return asArray(await apiRequest(llmOptionsPath(projectId)))
    .map(normalizeAgentLlmOption)
    .filter((option): option is AgentLlmOption => option !== null);
}

export async function fetchAgentLlmModels(
  projectId: string,
  configurationId: string,
): Promise<AgentModel[]> {
  const path = llmOptionsPath(projectId, `/${encodeURIComponent(configurationId)}/models`);
  return asArray(await apiRequest(path, { timeoutMs: PROVIDER_TIMEOUT_MS }))
    .filter(isObject)
    .map((record) => ({
      id: asString(record.modelId),
      name: asString(record.displayName) || asString(record.modelId),
      contextTokens: readOptionalNumber(record.contextTokens),
    }))
    .filter((model) => model.id);
}

/** The model's context capacity (null: the provider doesn't say) and the output default for it. */
export async function fetchModelContext(
  projectId: string,
  configurationId: string,
  modelId: string,
): Promise<{ contextTokens: number | null; maxOutputTokens: number | null }> {
  const path = llmOptionsPath(
    projectId,
    `/${encodeURIComponent(configurationId)}/model-context?modelId=${encodeURIComponent(modelId)}`,
  );
  const payload = await apiRequest(path, { timeoutMs: PROVIDER_TIMEOUT_MS });
  const record = isObject(payload) ? payload : {};
  return {
    contextTokens: readOptionalNumber(record.contextTokens),
    maxOutputTokens: readOptionalNumber(record.maxOutputTokens),
  };
}

export async function fetchAgentDefaults(projectId: string): Promise<AgentDefaults> {
  const payload = await apiRequest(llmOptionsPath(projectId, "/agent-defaults"));
  const record = isObject(payload) ? payload : {};
  return {
    maxOutputTokens: readOptionalNumber(record.maxOutputTokens),
    maxTokens: readOptionalNumber(record.maxTokens),
    maxCost: readOptionalNumber(record.maxCost),
    maxTurns: readOptionalNumber(record.maxTurns),
    maxToolCalls: readOptionalNumber(record.maxToolCalls),
    temperature: readOptionalNumber(record.temperature),
  };
}
