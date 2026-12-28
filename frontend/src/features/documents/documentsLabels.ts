import type { BadgeTone } from "../../components/Badge";
import { EMPTY_VALUE } from "../../utils/formatters";
import { toStageLabel } from "../aiWorkspace/documents/describeDocumentProgress";
import type { ProjectDocument } from "./types";

export const ALL_FILTER_VALUE = "all";
export const TABLE_PAGE_SIZE = 10;
export const SEARCH_DEBOUNCE_MS = 250;

export const DOCUMENTS_TITLE = "Documents";
export const DOCUMENTS_DESCRIPTION = "Documents ingested into the active project's knowledge base.";
export const DOCUMENTS_LOADING_MESSAGE = "Loading documents…";
export const DOCUMENTS_EMPTY_MESSAGE = "This project has no documents yet.";
export const DOCUMENTS_NO_MATCH_MESSAGE = "No documents match your search or filters.";
export const DOCUMENTS_NO_PROJECT_MESSAGE = "Select a project in the top bar to see its documents.";
export const DOCUMENT_SERVICE_UNAVAILABLE_MESSAGE =
  "Documents can't be shown right now: the document service isn't available.";
export const UNNAMED_DOCUMENT_LABEL = "Untitled document";

/** "Ready" for a document whose status says it is indexed, "Failed" for one that errored, and so on. */
const FAILED_STATUS = /fail|error|cancel|abort|reject/i;
const SUCCEEDED_STATUS =
  /(succeeded|success|complete|completed|finished|done|indexed|ready|processed|published)(?![a-z])/i;

export function getStatusTone(status: string): BadgeTone {
  if (!status) return "neutral";
  if (FAILED_STATUS.test(status)) return "danger";
  if (SUCCEEDED_STATUS.test(status)) return "success";
  return "warning";
}

export function formatStatusLabel(status: string): string {
  return toStageLabel(status) || EMPTY_VALUE;
}

export function compareText(first: string, second: string): number {
  return first.localeCompare(second, undefined, { sensitivity: "base" });
}

export function matchesSearch(document: ProjectDocument, searchText: string): boolean {
  const query = searchText.trim().toLowerCase();
  if (!query) return true;
  return [document.name, document.sourceKey].some((field) => field.toLowerCase().includes(query));
}
