import { apiRequest } from "../../api/apiClient";
import { AppError } from "../../errors";
import { asBoolean, asString, isObject } from "../../utils/guards";
import { normalizeToolIntegration } from "./api/toolsApi";
import type { ToolIntegration } from "./types";

export interface ToolRecord {
  id: string;
  name: string;
  description: string;
  kind: string;
  target: string;
  parametersSchema: unknown;
  effect: string;
  shaping: string;
  enabled: boolean;
  timeoutSeconds: number;
  maxRetries: number;
  retryBaseDelaySeconds: number;
  isIdempotent: boolean;
  requiresApproval: boolean;
  credentialKey: string;
  /** Set when the tool comes from an integration: it is read-only here. */
  integration: ToolIntegration | null;
}

export type ToolFormValues = Omit<ToolRecord, "id" | "integration">;

const EMPTY_SCHEMA = { type: "object", properties: {} };
export const EMPTY_TOOL: ToolFormValues = {
  name: "",
  description: "",
  kind: "http",
  target: "",
  parametersSchema: EMPTY_SCHEMA,
  effect: "",
  shaping: "",
  enabled: true,
  timeoutSeconds: 30,
  maxRetries: 0,
  retryBaseDelaySeconds: 1,
  isIdempotent: false,
  requiresApproval: false,
  credentialKey: "",
};

function toolsPath(projectId: string, toolId?: string) {
  const base = `/projects/${encodeURIComponent(projectId)}/tools`;
  return toolId ? `${base}/${encodeURIComponent(toolId)}` : base;
}

function normalizeTool(raw: unknown): ToolRecord {
  if (!isObject(raw) || !asString(raw.id))
    throw new AppError("UNKNOWN_ERROR", "Received an invalid tool from the server.");
  return {
    id: asString(raw.id),
    name: asString(raw.name),
    description: asString(raw.description),
    kind: asString(raw.kind),
    target: asString(raw.target),
    parametersSchema: raw.parametersSchema ?? EMPTY_SCHEMA,
    effect: asString(raw.effect),
    shaping: asString(raw.shaping),
    enabled: asBoolean(raw.enabled),
    timeoutSeconds: typeof raw.timeoutSeconds === "number" ? raw.timeoutSeconds : 30,
    maxRetries: typeof raw.maxRetries === "number" ? raw.maxRetries : 0,
    retryBaseDelaySeconds:
      typeof raw.retryBaseDelaySeconds === "number" ? raw.retryBaseDelaySeconds : 1,
    isIdempotent: asBoolean(raw.isIdempotent),
    requiresApproval: asBoolean(raw.requiresApproval),
    credentialKey: asString(raw.credentialKey),
    integration: normalizeToolIntegration(raw.integration),
  };
}

export async function fetchTools(projectId: string): Promise<ToolRecord[]> {
  const result = await apiRequest(toolsPath(projectId));
  if (!Array.isArray(result))
    throw new AppError("UNKNOWN_ERROR", "Received an invalid tool list from the server.");
  return result.map(normalizeTool);
}

export async function saveTool(
  projectId: string,
  values: ToolFormValues,
  toolId?: string,
): Promise<ToolRecord> {
  // The form may hold a whole record: what only the server decides is not sent back.
  const payload: Record<string, unknown> = { ...values };
  delete payload.integration;
  const raw = await apiRequest(toolsPath(projectId, toolId), {
    method: toolId ? "PUT" : "POST",
    body: payload,
  });
  return normalizeTool(raw);
}

export async function deleteTool(projectId: string, toolId: string): Promise<void> {
  await apiRequest(toolsPath(projectId, toolId), { method: "DELETE" });
}
