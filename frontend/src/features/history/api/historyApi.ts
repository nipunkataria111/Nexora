import { apiRequest } from "../../../api/apiClient";
import { toUserAddress } from "../../../api/backendLimits";
import { fetchAllItems } from "../../../api/pagination";
import {
  canResumeStatus,
  fetchRunJournal as fetchJournalPage,
  toRunStatus,
} from "../../aiWorkspace/api/runsApi";
import { AppError } from "../../../errors";
import { asString, isObject } from "../../../utils/guards";
import type { JournalEvent, WorkflowRun } from "../types";

/** Runs per page of the run list, newest first. */
export const RUNS_PAGE_SIZE = 10;

const JOURNAL_PAGE_SIZE = 200;
/** A guard against a server that never returns an empty page; 100 pages is 20,000 events. */
const MAX_JOURNAL_PAGES = 100;

const TIME_SPAN_PATTERN = /^(-)?(?:(\d+)\.)?(\d+):(\d{2}):(\d{2})(?:\.(\d+))?$/;

/**
 * Seconds in a .NET `TimeSpan` string: `hh:mm:ss`, `d.hh:mm:ss` or either with a fraction
 * (`00:01:02.3456789`). Null for anything else, so a duration is shown only when it is known.
 */
export function parseTimeSpan(value: unknown): number | null {
  if (typeof value !== "string") return null;
  const match = TIME_SPAN_PATTERN.exec(value.trim());
  if (!match) return null;
  const [, sign, days = "0", hours, minutes, seconds, fraction = "0"] = match;
  const totalSeconds =
    Number(days) * 86_400 +
    Number(hours) * 3_600 +
    Number(minutes) * 60 +
    Number(seconds) +
    Number(`0.${fraction}`);
  return sign ? -totalSeconds : totalSeconds;
}

function asTimestamp(value: unknown): string | null {
  const text = asString(value);
  return text && !Number.isNaN(new Date(text).getTime()) ? text : null;
}

function invalidResponse(resourceName: string): AppError {
  return new AppError("UNKNOWN_ERROR", `Received an invalid ${resourceName} from the server.`);
}

/** Seconds between a run's start and end; null while it runs or when either is missing. */
function readDuration(startedAt: string | null, finishedAt: string | null): number | null {
  if (!startedAt || !finishedAt) return null;
  return Math.max(0, (Date.parse(finishedAt) - Date.parse(startedAt)) / 1000);
}

/** A listed run → run. A run without an id cannot be opened, so it is dropped. */
function normalizeWorkflowRun(payload: unknown): WorkflowRun | null {
  if (!isObject(payload) || !asString(payload.id)) return null;
  const status = asString(payload.status);
  const createdAt = asTimestamp(payload.createdAt);
  const finishedAt = asTimestamp(payload.finishedAt);
  return {
    id: asString(payload.id),
    status: toRunStatus(status),
    runBy: asString(payload.initiatedBy),
    runByName: "",
    agent: "",
    currentStep: asString(payload.currentStep),
    durationSeconds: readDuration(asTimestamp(payload.startedAt), finishedAt),
    createdAt,
    updatedAt: finishedAt ?? createdAt,
    canResume: canResumeStatus(status),
    resumeReason: "",
    failureCode: asString(payload.failureCode),
  };
}

/** Display names by lower-cased user id (subject) and email, as `resolveUserName` looks them up. */
export type UserNames = Record<string, string>;

function readUserNames(records: unknown, names: UserNames): void {
  if (!Array.isArray(records)) return;
  records.forEach((record) => {
    if (!isObject(record)) return;
    const userId = asString(record.userId) || asString(record.id);
    const email = userId ? toUserAddress(record.email, userId) : "";
    const name = asString(record.displayName) || email;
    if (!name) return;
    [userId, email].filter(Boolean).forEach((key) => {
      // The first source wins: a project's own member list is the closest match.
      names[key.toLowerCase()] ??= name;
    });
  });
}

async function readOptional(path: string, signal?: AbortSignal): Promise<unknown[] | null> {
  try {
    return await fetchAllItems(path, signal);
  } catch {
    return null;
  }
}

/**
 * `initiatedBy` is the id of the user who started the run, not a name. The project's members and
 * the user list pair ids with names, and each needs its own permission, so each is optional: a
 * source that can't be read is skipped and runs fall back to the id (see `resolveUserName`).
 */
export async function fetchProjectUserNames(
  projectId: string,
  signal?: AbortSignal,
): Promise<UserNames> {
  const [members, users] = await Promise.all([
    readOptional(`/projects/${encodeURIComponent(projectId)}/members`, signal),
    readOptional("/admin/users", signal),
  ]);
  const names: UserNames = {};
  readUserNames(members, names);
  readUserNames(users, names);
  return names;
}
/** The user's name when known; otherwise the id as the backend sent it, never a guess. */
export function resolveUserName(
  run: Pick<WorkflowRun, "runBy" | "runByName">,
  userNames: UserNames,
): string {
  return run.runByName || (userNames[run.runBy.toLowerCase()] ?? run.runBy);
}

function byNewestFirst(first: WorkflowRun, second: WorkflowRun): number {
  return Date.parse(second.createdAt ?? "") - Date.parse(first.createdAt ?? "") || 0;
}

/** One page of a workflow's runs, newest first. */
export interface WorkflowRunsPage {
  runs: WorkflowRun[];
  /** The page came back full, so older runs may follow on the next one. */
  hasMore: boolean;
}

/**
 * Page `page` (1 = the newest runs) of the workflow's runs. The list is cursor-paged, so a later
 * page is reached by following the cursors before it.
 */
export async function fetchWorkflowRuns(
  projectId: string,
  workflowId: string,
  { page = 1, signal }: { page?: number; signal?: AbortSignal } = {},
): Promise<WorkflowRunsPage> {
  const path = `/projects/${encodeURIComponent(projectId)}/runs`;
  let cursor = "";
  for (let pageNumber = 1; ; pageNumber += 1) {
    const query = new URLSearchParams({ workflowId, limit: String(RUNS_PAGE_SIZE) });
    if (cursor) query.set("cursor", cursor);
    const payload = await apiRequest(`${path}?${query}`, { signal });
    if (!isObject(payload) || !Array.isArray(payload.items)) throw invalidResponse("run list");
    cursor = isObject(payload.page) ? asString(payload.page.nextCursor) : "";
    if (pageNumber === page) {
      return {
        runs: payload.items
          .map(normalizeWorkflowRun)
          .filter((run): run is WorkflowRun => run !== null)
          .sort(byNewestFirst),
        hasMore: cursor !== "",
      };
    }
    if (!cursor) return { runs: [], hasMore: false };
  }
}

/** The listed runs, newest first and each once: a run on two pages (they shift as runs start) keeps its newest copy. */
export function mergeRunPages(...pages: ReadonlyArray<readonly WorkflowRun[]>): WorkflowRun[] {
  const runsById = new Map<string, WorkflowRun>();
  pages.flat().forEach((run) => {
    if (!runsById.has(run.id)) runsById.set(run.id, run);
  });
  return [...runsById.values()].sort(byNewestFirst);
}

/** A run's whole journal, in sequence order: pages are read until an empty one. */
export async function fetchRunJournal(
  projectId: string,
  runId: string,
  signal?: AbortSignal,
): Promise<JournalEvent[]> {
  const events: JournalEvent[] = [];
  let afterSequence = 0;
  for (let pageIndex = 0; pageIndex < MAX_JOURNAL_PAGES; pageIndex += 1) {
    const page = await fetchJournalPage(projectId, runId, afterSequence, JOURNAL_PAGE_SIZE, signal);
    const lastSequence = page.at(-1)?.sequence;
    if (lastSequence === undefined || lastSequence <= afterSequence) break;
    events.push(
      ...page.map(({ sequence, type, data, timestamp }) => ({
        sequence,
        type,
        data,
        timestamp: asTimestamp(timestamp),
      })),
    );
    afterSequence = lastSequence;
  }
  return events.sort((first, second) => first.sequence - second.sequence);
}
