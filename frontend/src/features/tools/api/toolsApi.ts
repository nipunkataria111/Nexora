import { fetchAllItems } from "../../../api/pagination";
import { updateVersioned } from "../../../api/versioned";
import { AppError } from "../../../errors";
import { asBoolean, asString, isObject } from "../../../utils/guards";
import type { ToolIntegration, ToolSummary } from "../types";

/** Tools live inside a project on the backend (`/projects/{projectId}/tools`). */
function toolsPath(projectId: string, toolId = ""): string {
  return `/projects/${encodeURIComponent(projectId)}/tools${toolId ? `/${encodeURIComponent(toolId)}` : ""}`;
}

/** `parametersSchema` is a JSON object; tolerate it arriving as JSON text. */
function readParametersSchema(rawValue: unknown): Record<string, unknown> {
  if (isObject(rawValue)) return rawValue;
  if (typeof rawValue !== "string") return {};
  try {
    const parsedValue: unknown = JSON.parse(rawValue);
    return isObject(parsedValue) ? parsedValue : {};
  } catch {
    return {};
  }
}

/** The settings `PATCH …/tools/{id}` accepts. */
const UPDATE_TOOL_FIELDS = [
  "name",
  "description",
  "target",
  "parametersSchema",
  "effect",
  "resultShaping",
  "enabled",
  "timeoutSeconds",
  "maxRetries",
  "retryBaseDelaySeconds",
  "isIdempotent",
  "requiresApproval",
  "secretRefId",
] as const;

export function normalizeToolIntegration(payload: unknown): ToolIntegration | null {
  if (!isObject(payload) || !asString(payload.id)) return null;
  return {
    id: asString(payload.id),
    name: asString(payload.name),
    isAvailable: asBoolean(payload.available),
    isAssignable: asBoolean(payload.assignable),
    unavailableReason: asString(payload.unavailableReason),
  };
}

export function normalizeToolSummary(payload: unknown): ToolSummary {
  if (!isObject(payload) || !asString(payload.id)) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid tool from the server.");
  }
  return {
    id: asString(payload.id),
    name: asString(payload.name),
    description: asString(payload.description),
    effect: asString(payload.effect),
    integration: normalizeToolIntegration(payload.integration),
    enabled: asBoolean(payload.enabled, true),
    target: asString(payload.target),
    parametersSchema: readParametersSchema(payload.parametersSchema),
    requiresApproval: asBoolean(payload.requiresApproval),
    updateFields: Object.fromEntries(
      UPDATE_TOOL_FIELDS.filter((field) => field in payload).map((field) => [
        field,
        payload[field],
      ]),
    ),
  };
}

export async function fetchTools(projectId: string): Promise<ToolSummary[]> {
  return (await fetchAllItems(toolsPath(projectId))).map(normalizeToolSummary);
}

/** Sets whether calls to a tool wait for a person; only that setting is changed. */
export async function saveToolApproval(
  projectId: string,
  tool: ToolSummary,
  requiresApproval: boolean,
): Promise<ToolSummary> {
  const payload = await updateVersioned(toolsPath(projectId, tool.id), { requiresApproval });
  // A response without the tool still means the setting was saved.
  return isObject(payload) && asString(payload.id)
    ? normalizeToolSummary(payload)
    : { ...tool, requiresApproval, updateFields: { ...tool.updateFields, requiresApproval } };
}
