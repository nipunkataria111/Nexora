import { nanoid } from "@reduxjs/toolkit";
import type { PhaseDraft } from "../types";

export function createBlankPhase(): PhaseDraft {
  return { draftKey: `phase-${nanoid()}`, name: "", description: "", roleIds: [] };
}

export function updatePhaseDraft(
  phases: readonly PhaseDraft[],
  draftKey: string,
  changes: Partial<Pick<PhaseDraft, "name" | "description" | "roleIds">>,
): PhaseDraft[] {
  return phases.map((phase) => (phase.draftKey === draftKey ? { ...phase, ...changes } : phase));
}

export function removePhaseDraft(phases: readonly PhaseDraft[], draftKey: string): PhaseDraft[] {
  return phases.filter((phase) => phase.draftKey !== draftKey);
}

/** Swaps a row with its neighbour; `step` is -1 (earlier) or 1 (later). */
export function movePhaseDraft(
  phases: readonly PhaseDraft[],
  draftKey: string,
  step: -1 | 1,
): PhaseDraft[] {
  const from = phases.findIndex((phase) => phase.draftKey === draftKey);
  const to = from + step;
  if (from === -1 || to < 0 || to >= phases.length) return [...phases];
  const moved = [...phases];
  [moved[from], moved[to]] = [moved[to], moved[from]];
  return moved;
}

/** The rows that hold anything: blank rows are ignored. */
export function filledPhaseDrafts(phases: readonly PhaseDraft[]): PhaseDraft[] {
  return phases.filter(
    (phase) => phase.name.trim() || phase.description.trim() || phase.roleIds.length > 0,
  );
}
