import { apiRequest } from "../../../api/apiClient";
import { AppError } from "../../../errors";
import { asArray, asString, isObject } from "../../../utils/guards";
import type { Permission } from "../types";

/** `GET /permissions`: the global catalogue. Permissions are identified by their code. */
const PERMISSIONS_PATH = "/permissions";

/** A catalogue entry (`{ code, scope, category, description }`) → permission. */
export function normalizePermission(payload: unknown): Permission {
  if (!isObject(payload) || !asString(payload.code)) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid permission from the server.");
  }
  const code = asString(payload.code);
  return {
    id: code,
    code,
    name: code,
    description: asString(payload.description),
    category: asString(payload.category).trim(),
  };
}

export async function fetchPermissions(): Promise<Permission[]> {
  return asArray(await apiRequest(PERMISSIONS_PATH)).map((entry) => normalizePermission(entry));
}
