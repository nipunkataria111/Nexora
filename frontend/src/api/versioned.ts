import { isObject } from "../utils/guards";
import { apiRequest } from "./apiClient";

/** A resource with the version (`ETag`) that an update must name in `If-Match`. */
export async function fetchVersioned(
  path: string,
): Promise<{ record: Record<string, unknown>; version: string }> {
  let version = "";
  const payload = await apiRequest(path, {
    onResponse: (response) => {
      version = response.headers.get("ETag") ?? "";
    },
  });
  return { record: isObject(payload) ? payload : {}, version };
}

/**
 * Updates a resource the backend protects with `If-Match` (it answers 412 if someone else changed
 * it meanwhile). `version` is read just before when the caller hasn't already read it.
 */
export async function updateVersioned(
  path: string,
  body: unknown,
  { method = "PATCH", version }: { method?: "PATCH" | "PUT"; version?: string } = {},
): Promise<unknown> {
  const ifMatch = version ?? (await fetchVersioned(path)).version;
  return apiRequest(path, { method, body, headers: { "If-Match": ifMatch } });
}
