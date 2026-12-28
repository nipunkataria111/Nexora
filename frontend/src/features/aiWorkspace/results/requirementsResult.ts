import { isObject } from "../../../utils/guards";

/**
 * A structured result the execution view can show as a table: a list of requirement records.
 *
 * PROPOSED CONTRACT: the backend returns a run's output only as free text (workflow variables),
 * so there is no confirmed shape for this. `parseRequirementsResult` accepts the JSON shape
 * proposed in docs/backend-integration-gaps.md and returns null for anything else, so ordinary
 * text results are never reinterpreted.
 */
export interface RequirementRecord {
  id: string;
  text: string;
  /** e.g. "High", "Medium"; shown as given. */
  priority: string;
  /** Extra flags shown as chips next to the priority, e.g. "Gap". */
  flags: string[];
}

export interface RequirementsResult {
  title: string;
  /** A one-line summary under the title; derived from the records when the data has none. */
  summary: string;
  requirements: RequirementRecord[];
}

const DEFAULT_TITLE = "Requirements";

function readText(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function readRecord(rawRecord: unknown): RequirementRecord | null {
  if (!isObject(rawRecord)) return null;
  const id = readText(rawRecord.id);
  const text = readText(rawRecord.text);
  if (!id || !text) return null;
  const flags = Array.isArray(rawRecord.flags) ? rawRecord.flags.map(readText).filter(Boolean) : [];
  return { id, text, priority: readText(rawRecord.priority), flags };
}

export function summarizeRequirements(requirements: readonly RequirementRecord[]): string {
  const flaggedCount = requirements.filter((requirement) => requirement.flags.length > 0).length;
  const countText = `${requirements.length} requirement${requirements.length === 1 ? "" : "s"}`;
  return flaggedCount > 0 ? `${countText} · ${flaggedCount} flagged` : countText;
}

/** The proposed `{ title?, summary?, requirements: [{ id, text, priority?, flags? }] }` as JSON text. */
export function parseRequirementsResult(outputText: string): RequirementsResult | null {
  const trimmedText = outputText.trim();
  if (!trimmedText.startsWith("{")) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmedText);
  } catch {
    return null;
  }
  if (!isObject(parsed) || !Array.isArray(parsed.requirements)) return null;
  const requirements = parsed.requirements
    .map(readRecord)
    .filter((record): record is RequirementRecord => record !== null);
  if (requirements.length === 0 || requirements.length !== parsed.requirements.length) return null;
  return {
    title: readText(parsed.title) || DEFAULT_TITLE,
    summary: readText(parsed.summary) || summarizeRequirements(requirements),
    requirements,
  };
}

function escapeCsvCell(cellText: string): string {
  // Cells that start with a formula character are prefixed so spreadsheets read them as text.
  const safeText = /^[=+\-@]/.test(cellText) ? `'${cellText}` : cellText;
  return /[",\n\r]/.test(safeText) ? `"${safeText.replaceAll('"', '""')}"` : safeText;
}

/** The records as CSV text, one row per requirement. */
export function buildRequirementsCsv(requirements: readonly RequirementRecord[]): string {
  const headerRow = ["ID", "Requirement", "Priority", "Flags"];
  const dataRows = requirements.map((requirement) => [
    requirement.id,
    requirement.text,
    requirement.priority,
    requirement.flags.join("; "),
  ]);
  return [headerRow, ...dataRows].map((row) => row.map(escapeCsvCell).join(",")).join("\r\n");
}
