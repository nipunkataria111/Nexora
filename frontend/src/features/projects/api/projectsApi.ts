import { fetchAllItems } from "../../../api/pagination";
import { AppError } from "../../../errors";
import { asString, isObject } from "../../../utils/guards";
import type { ProjectSummary } from "../types";

function normalizeProjectSummary(payload: unknown): ProjectSummary {
  if (!isObject(payload) || !asString(payload.id)) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid project from the server.");
  }
  return { id: asString(payload.id), name: asString(payload.name) };
}

/** The backend's default list leaves archived projects out, so they are read as well. */
async function requestAllProjectRecords(): Promise<unknown[]> {
  const [current, archived] = await Promise.all([
    fetchAllItems("/projects"),
    fetchAllItems("/projects?status=archived"),
  ]);
  return [...current, ...archived];
}

/** How long a fetched list is reused, so one page load doesn't request it twice. */
const REUSE_WINDOW_MS = 30_000;

let sharedRequest: { promise: Promise<unknown[]>; startedAt: number } | null = null;

/**
 * Every page of `GET /projects` (`{ items, page: { nextCursor } }`). The top-bar switcher and the
 * Project Configuration screens both need it when a page loads; they share one request, reused for
 * a short window. Any project change calls `invalidateProjectRecords`, and a failed request
 * isn't reused.
 */
export function fetchAllProjectRecords(): Promise<unknown[]> {
  const isReusable = sharedRequest && Date.now() - sharedRequest.startedAt < REUSE_WINDOW_MS;
  if (!sharedRequest || !isReusable) {
    const promise = requestAllProjectRecords();
    sharedRequest = { promise, startedAt: Date.now() };
    promise.catch(() => {
      if (sharedRequest?.promise === promise) sharedRequest = null;
    });
  }
  return sharedRequest.promise;
}

/** Call after creating or changing a project so the next read is fresh. */
export function invalidateProjectRecords(): void {
  sharedRequest = null;
}

/** Projects the user can access, for the top-bar switcher. */
export async function fetchProjects(): Promise<ProjectSummary[]> {
  return (await fetchAllProjectRecords()).map(normalizeProjectSummary);
}
