import { apiRequest } from "../api/apiClient";
import { AppError } from "../errors";
import { isObject } from "../utils/guards";
import type { Capabilities } from "./types";

export interface LoadedCapabilities {
  platform: Capabilities;
  /** The actions for the project that was asked about; null when none was. */
  project: Capabilities | null;
  /** Project actions allowed without a project of one's own (the backend's platform exception); empty otherwise. */
  implicitProject: Capabilities;
}

/** Only a literal `true` is an allowance; anything else is a denial. */
function normalizeCapabilities(value: unknown): Capabilities {
  if (!isObject(value)) return {};
  return Object.fromEntries(Object.entries(value).map(([id, allowed]) => [id, allowed === true]));
}

export function normalizeCapabilitiesPayload(payload: unknown): LoadedCapabilities {
  if (!isObject(payload) || !isObject(payload.platform)) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid access response from the server.");
  }
  const project = isObject(payload.project) ? normalizeCapabilities(payload.project.actions) : null;
  return {
    platform: normalizeCapabilities(payload.platform),
    project,
    implicitProject: normalizeCapabilities(payload.implicitProject),
  };
}

/**
 * `GET /me/capabilities[?projectId=]` → what the caller may do. Throws for anything other than a definite answer, so a network or server
 * failure is reported as "unavailable" instead of silently becoming a denial or a grant.
 */
export async function fetchCapabilities(projectId?: string | null): Promise<LoadedCapabilities> {
  const query = projectId ? `?projectId=${encodeURIComponent(projectId)}` : "";
  return normalizeCapabilitiesPayload(await apiRequest(`/me/capabilities${query}`));
}

/** `POST /authz/simulate`: what a hypothetical holder of these permissions could do (access-preview mode). */
export async function simulateCapabilities(
  permissions: readonly string[],
): Promise<LoadedCapabilities> {
  const payload = await apiRequest("/authz/simulate", {
    method: "POST",
    body: { permissions: [...permissions] },
  });
  if (!isObject(payload))
    throw new AppError("UNKNOWN_ERROR", "Received an invalid access response from the server.");
  return {
    platform: normalizeCapabilities(payload.platform),
    project: normalizeCapabilities(payload.project),
    implicitProject: {},
  };
}
