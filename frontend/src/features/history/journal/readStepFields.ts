import { asString, isObject } from "../../../utils/guards";
import type { JournalReference } from "../types";

/**
 * Readers for the string fields the backend puts in a step's journal events (`StepCompleted`
 * carries `input`, `output`, `tools`, `skills`, `executionTimeTaken`, `tokenUsage`). Each value is
 * JSON text; every reader returns "nothing" for a missing or unreadable value, never a guess.
 */

/** `StepCompleted` fields this screen reads itself; anything else is listed as "other". */
export const CONSUMED_STEP_FIELDS: ReadonlySet<string> = new Set([
  "stepId",
  "type",
  "state",
  "agentId",
  "agentName",
  "agentIds",
  "agentNames",
  "tokenUsage",
  "input",
  "exactInput",
  "output",
  "tools",
  "skills",
  "executionTimeTaken",
  "code",
  "message",
]);

function parseJson(raw: string | undefined): unknown {
  if (!raw) return undefined;
  try {
    return JSON.parse(raw);
  } catch {
    return undefined;
  }
}

/** Property lookup that ignores case: .NET serialises record properties as declared ("Id"). */
function readProperty(record: Record<string, unknown>, name: string): unknown {
  const key = Object.keys(record).find((candidate) => candidate.toLowerCase() === name);
  return key === undefined ? undefined : record[key];
}

function toText(value: unknown): string {
  return typeof value === "string" ? value : (JSON.stringify(value, null, 2) ?? "");
}

/**
 * The agent's input or output: one text per agent. A single agent is a JSON string; parallel
 * agents are a JSON array. Text that is not JSON is kept as it is.
 */
export function readAgentTexts(raw: string | undefined): string[] {
  if (raw === undefined || raw === "") return [];
  const parsed = parseJson(raw);
  if (parsed === undefined) return [raw];
  return (Array.isArray(parsed) ? parsed : [parsed]).map(toText);
}

/** Tools or skills a step could use: `[{ Id, Name }]` (or plain strings). */
export function readReferences(raw: string | undefined): JournalReference[] {
  const parsed = parseJson(raw);
  if (!Array.isArray(parsed)) return [];
  return parsed.flatMap((item): JournalReference[] => {
    if (typeof item === "string") return item ? [{ id: item, name: item }] : [];
    if (!isObject(item)) return [];
    const id = asString(readProperty(item, "id"));
    const name = asString(readProperty(item, "name")) || id;
    return id || name ? [{ id: id || name, name }] : [];
  });
}

/** `{ "milliseconds": n, "seconds": n }`: how long the agent call took. Null when absent. */
export function readExecutionSeconds(raw: string | undefined): number | null {
  const parsed = parseJson(raw);
  if (!isObject(parsed)) return null;
  const seconds = readProperty(parsed, "seconds");
  if (typeof seconds === "number" && Number.isFinite(seconds)) return seconds;
  const milliseconds = readProperty(parsed, "milliseconds");
  return typeof milliseconds === "number" && Number.isFinite(milliseconds)
    ? milliseconds / 1000
    : null;
}
