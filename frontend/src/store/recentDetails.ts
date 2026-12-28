import type { Middleware } from "@reduxjs/toolkit";
import { asString, isObject } from "../utils/guards";

/** How long a record the server just returned is reused instead of being fetched again. */
export const RECENT_DETAIL_MS = 30_000;

/** Slices whose thunks resolve with a full record (`{ id, … }`) on load, create and save. */
const TRACKED_SLICES = new Set(["agents", "skills", "workflows", "projectConfiguration"]);

const PROJECT_CHANGED_ACTION = "projects/activeProjectChanged";

export type RecentDetailScope = "agents" | "skills" | "workflows" | "projectConfiguration";

export interface RecentDetails {
  /** Whether the server returned this record (on a load, create or save) in the last 30 s. */
  isRecent: (scope: RecentDetailScope, id: string) => boolean;
  middleware: Middleware;
}

/**
 * Remembers when each record last came back from the server, so a detail screen opened right
 * after it was loaded or saved (e.g. Save, then back to the detail page) reuses it instead of
 * requesting it again. Switching project forgets everything. One per store.
 */
export function createRecentDetails(now: () => number = Date.now): RecentDetails {
  const receivedAtByKey = new Map<string, number>();
  const toKey = (scope: string, id: string) => `${scope}:${id}`;

  const middleware: Middleware = () => (next) => (action) => {
    const result = next(action);
    if (!isObject(action)) return result;
    const actionType = asString(action.type);
    if (actionType === PROJECT_CHANGED_ACTION) {
      receivedAtByKey.clear();
      return result;
    }
    const scope = actionType.split("/")[0];
    const isFulfilled = isObject(action.meta) && action.meta.requestStatus === "fulfilled";
    const recordId = isObject(action.payload) ? asString(action.payload.id) : "";
    if (isFulfilled && recordId && TRACKED_SLICES.has(scope)) {
      receivedAtByKey.set(toKey(scope, recordId), now());
    }
    return result;
  };

  return {
    middleware,
    isRecent: (scope, id) => {
      const receivedAt = receivedAtByKey.get(toKey(scope, id));
      return receivedAt !== undefined && now() - receivedAt < RECENT_DETAIL_MS;
    },
  };
}
