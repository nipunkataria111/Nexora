import type { BadgeTone } from "../../../components/Badge";
import type { RunStepStatus, RunViewPhase, RunViewStep } from "./runViewTypes";

/** How a run's overall state reads in the pipeline header and the Agent Workflow panel. */
export const RUN_PHASE_DISPLAY: Record<RunViewPhase, { label: string; tone: BadgeTone }> = {
  starting: { label: "Starting", tone: "info" },
  running: { label: "Running", tone: "info" },
  needs_input: { label: "Awaiting Human Input", tone: "warning" },
  completed: { label: "Completed", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
  cancelled: { label: "Cancelled", tone: "neutral" },
  interrupted: { label: "Interrupted", tone: "warning" },
};

/** The status word under a step's marker in the pipeline. */
export const STEP_STATUS_LABEL: Record<RunStepStatus, string> = {
  queued: "Queued",
  running: "Running",
  needs_input: "Needs Input",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
  interrupted: "Interrupted",
};

/** The line under an agent's name in the panel when the step has nothing of its own to preview. */
export const STEP_DETAIL_FALLBACK: Record<RunStepStatus, string> = {
  queued: "Waiting for its turn",
  running: "In progress",
  needs_input: "Waiting for missing information",
  completed: "Completed",
  failed: "Stopped with an error",
  cancelled: "Cancelled",
  interrupted: "Stopped before it finished",
};

/** "48s", "1m 7s": whole seconds, minutes only when there are some. */
export function formatStepDuration(totalMs: number): string {
  const wholeSeconds = Math.max(0, Math.round(totalMs / 1000));
  const minutes = Math.floor(wholeSeconds / 60);
  const seconds = wholeSeconds % 60;
  return minutes === 0 ? `${seconds}s` : `${minutes}m ${seconds}s`;
}

/** "agent" when every step is performed by an agent, otherwise the neutral "step". */
export function getStepNoun(steps: readonly RunViewStep[]): "agent" | "step" {
  return steps.length > 0 && steps.every((step) => step.agents.length > 0) ? "agent" : "step";
}

/** The banner in the panel for a run that is not simply working or done. */
export function describeRunBanner(
  phase: RunViewPhase,
  isCancelling: boolean,
  currentStepName: string | null,
): { text: string; tone: "warning" | "danger" | "info" } | null {
  if (isCancelling) return { text: "Cancelling the workflow…", tone: "info" };
  switch (phase) {
    case "needs_input":
      return {
        text: "Workflow paused. Waiting for your response. Remaining agents stay queued.",
        tone: "warning",
      };
    case "failed":
      return {
        text: currentStepName
          ? `Workflow stopped: ${currentStepName} failed.`
          : "Workflow stopped with an error.",
        tone: "danger",
      };
    case "interrupted":
      return {
        text: "Workflow was interrupted. Resume it from the conversation to continue.",
        tone: "warning",
      };
    case "cancelled":
      return { text: "Workflow was cancelled before it finished.", tone: "warning" };
    default:
      return null;
  }
}

/** The name a step goes by in the panel: its agents, or its own label when no agent performs it. */
export function getStepDisplayName(step: RunViewStep): string {
  return step.agents.length > 0 ? step.agents.map((agent) => agent.name).join(", ") : step.label;
}

/** "48s", "1m 52s"; the elapsed time of a step still running is measured against `nowMs`. */
export function describeStepDuration(step: RunViewStep, nowMs: number | null): string | null {
  const elapsedMs =
    step.durationMs ??
    (step.startedAtMs !== null && nowMs !== null ? Math.max(0, nowMs - step.startedAtMs) : null);
  if (elapsedMs === null) return null;
  return formatStepDuration(elapsedMs);
}

/** "Started 10:42 · Elapsed 6m 18s", the timing line of the panel. */
export function describeRunTiming(
  startedAtMs: number | null,
  endedAtMs: number | null,
  nowMs: number | null,
): string | null {
  if (startedAtMs === null) return null;
  const startedText = new Date(startedAtMs).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
  const finishedAtMs = endedAtMs ?? nowMs;
  if (finishedAtMs === null) return `Started ${startedText}`;
  const elapsedText = formatStepDuration(finishedAtMs - startedAtMs);
  return `Started ${startedText} · ${endedAtMs === null ? "Elapsed" : "Took"} ${elapsedText}`;
}
