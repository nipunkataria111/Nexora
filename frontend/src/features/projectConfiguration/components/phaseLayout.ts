import type { PlanPhase } from "../types";

/**
 * The graph's columns: a phase sits one column after the latest phase it depends on, so arrows only
 * point rightwards and phases that can run side by side share a column. Phases arrive in order and
 * only depend on earlier ones, so one pass is enough.
 */
export function toPhaseColumns(phases: readonly PlanPhase[]): PlanPhase[][] {
  const columnById = new Map<string, number>();
  const columns: PlanPhase[][] = [];
  for (const phase of phases) {
    const column = Math.max(-1, ...phase.dependsOn.map((id) => columnById.get(id) ?? -1)) + 1;
    columnById.set(phase.id, column);
    (columns[column] ??= []).push(phase);
  }
  return columns;
}

export interface CardBox {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** An arrow from the right edge of one card to the left edge of another, as an SVG path. */
export function connectorPath(from: CardBox, to: CardBox): string {
  const startX = from.left + from.width;
  const startY = from.top + from.height / 2;
  const endY = to.top + to.height / 2;
  const bend = (to.left - startX) / 2;
  return `M ${startX} ${startY} C ${startX + bend} ${startY}, ${to.left - bend} ${endY}, ${to.left} ${endY}`;
}
