import type { SkillFile } from "../skills/types";

export const AGENT_STATUSES = ["active", "draft", "paused"] as const;
export type AgentStatus = (typeof AGENT_STATUSES)[number];

export const AGENT_SCOPES = ["global", "project"] as const;
export type AgentScope = (typeof AGENT_SCOPES)[number];

export interface AgentSkillReference {
  /** The id the agent uses: its own copy's (`agent-<agentId>-…`) when it has one. */
  id: string;
  /** The Skill Library skill it is, or was copied from. Equals `id` when the agent uses it as is. */
  baseSkillId: string;
  /** "" when the backend names none; the views name it from the Skill Library. */
  name: string;
  /** True when the agent uses its own edited copy instead of the Skill Library original. */
  isAgentSpecificCopy: boolean;
  /** The skill is in the agent's prompt from the first model call, instead of loaded on demand. */
  preload?: boolean;
}

export interface AgentSummary {
  id: string;
  name: string;
  /** Not stored by the backend yet: always empty ("—"). */
  description: string;
  /** Not stored by the backend yet: null ("—"). */
  status: AgentStatus | null;
  /** Backend `modelId`. */
  modelName: string;
  skills: AgentSkillReference[];
}

/** Backend fields the designs don't show; kept so a save sends them back unchanged. */
export interface AgentBackendSettings {
  /** Edited on the form (`AgentFormValues.instructions`); the form value is what's sent. */
  instructions: string;
  /** Backend `maxOutputTokens`: the agent's per-response output limit. */
  maxTokens: number | null;
  /** Backend `maxTokens`: the tokens one run of the agent may use in total. */
  maxRunTokens: number | null;
  /** Backend `contextTokens`: the agent's context budget; null = the model's context capacity. */
  contextTokens: number | null;
  temperature: number | null;
  /** Backend `generationOptions` (e.g. `top_p`), sent back on save with the form's edits applied. */
  generationOptions: Record<string, unknown>;
  maxCost: number | null;
  maxTurns: number | null;
  maxToolCalls: number | null;
}

export interface AgentDetail extends AgentSummary {
  scope: AgentScope;
  /** Backend `llmId`. */
  llmConfigurationId: string;
  /** The agent's own edited copy of its primary skill. No backend yet: always null. */
  skillCopy: AgentSkillCopy | null;
  backendSettings: AgentBackendSettings;
  /** Backend `tools`: ids of the project tools the agent can call. Not shown; sent back on save. */
  toolIds: string[];
  /** Non-blocking findings from the backend about the agent's model (e.g. no longer listed). */
  runtimeWarnings: string[];
}

/** An edited copy of a Skill Library skill that only this agent uses. */
export interface AgentSkillCopy {
  baseSkillId: string;
  baseSkillVersion: string;
  files: SkillFile[];
}

export interface AgentFormValues {
  name: string;
  description: string;
  llmConfigurationId: string;
  modelName: string;
  skillId: string;
  /** Backend `instructions`: the agent's system prompt. */
  instructions: string;
  /** The longest response the agent may generate (backend `maxOutputTokens`), kept as text while editing. */
  maxTokens: string;
  /** The agent's context budget (backend `contextTokens`); blank = the model's context capacity. */
  contextTokens: string;
  /** Tokens one run of this agent may use in total (backend `maxTokens`). Required to activate it. */
  maxRunTokens: string;
  /** The most one run of this agent may cost (backend `maxCost`). Required to activate it. */
  maxRunCost: string;
  /** Model turns one run may take (backend `maxTurns`). Required to activate it. */
  maxTurns: string;
  /** Tool calls one run may make (backend `maxToolCalls`). Required to activate it. */
  maxToolCalls: string;
  /** Sampling temperature (required to activate the agent); blank on a draft leaves it unset. */
  temperature: string;
  /** Nucleus sampling (generation option `top_p`); blank = the provider default. */
  topP: string;
  /** Project tool ids the agent can call. */
  toolIds: string[];
}

export type AgentFormField = Exclude<keyof AgentFormValues, "toolIds">;

export type AgentSaveMode = "create" | "draft";
