import { HttpResponse } from "msw";

/**
 * Requests are matched on any origin and any API base (`/api` in mock mode), so the same
 * handlers serve dev (browser) and tests (node). Paths mirror the real backend under `/api/v1`.
 */
export const API_PREFIX = "*/api";

/** Problem details, as the backend returns them (RFC 7807 with a `code`). */
function problem(status: number, title: string, code: string, extra: object = {}) {
  return HttpResponse.json(
    { type: "about:blank", title, status, code, traceId: "mock-trace", ...extra },
    { status, headers: { "Content-Type": "application/problem+json" } },
  );
}

export const notFoundProblem = () => problem(404, "Not Found", "not_found");

export const conflictProblem = (title: string) => problem(409, title, "conflict");

/** `403` with the backend's machine-readable reason, e.g. `admin.required`. */
export const forbiddenProblem = (title: string, code: string) => problem(403, title, code);

/** ASP.NET validation problem: field names in PascalCase, each with a list of messages. */
export function validationProblem(fieldErrors: Record<string, string>) {
  const errors = Object.fromEntries(
    Object.entries(fieldErrors).map(([fieldName, message]) => [
      fieldName.charAt(0).toUpperCase() + fieldName.slice(1),
      [message],
    ]),
  );
  return problem(400, "One or more validation errors occurred.", "validation", { errors });
}

export function readString(body: Record<string, unknown>, fieldName: string): string {
  const fieldValue = body[fieldName];
  return typeof fieldValue === "string" ? fieldValue.trim() : "";
}

export function readStringList(body: Record<string, unknown>, fieldName: string): string[] {
  const fieldValue = body[fieldName];
  return Array.isArray(fieldValue)
    ? fieldValue.filter((item): item is string => typeof item === "string")
    : [];
}

export function readOptionalNumber(
  body: Record<string, unknown>,
  fieldName: string,
): number | null {
  const fieldValue = body[fieldName];
  return typeof fieldValue === "number" ? fieldValue : null;
}

export async function readJsonBody(request: Request): Promise<Record<string, unknown>> {
  const body: unknown = await request.json();
  return typeof body === "object" && body !== null ? (body as Record<string, unknown>) : {};
}

export const nowIso = () => new Date().toISOString();
