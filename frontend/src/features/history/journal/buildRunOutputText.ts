import type { RunOutputItem } from "../types";
import { formatJournalValue } from "./formatJournalValue";

/**
 * The run's output as one text, for saving to a file. One item is the output itself; several
 * (parallel agents) each go under their label, as they are shown.
 */
export function buildRunOutputText(items: readonly RunOutputItem[]): string {
  if (items.length === 1) return formatJournalValue(items[0].text);
  return items.map(({ label, text }) => `## ${label}\n\n${formatJournalValue(text)}`).join("\n\n");
}
