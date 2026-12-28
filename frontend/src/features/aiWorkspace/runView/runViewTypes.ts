import type { RunApprovalState } from "../approvals/runApprovals";
import type { RunInputState } from "../humanInput/runInputRequests";

/**
 * What the execution view shows about one backend run. Everything here is derived from the run,
 * its journal and its workflow definition (see `deriveRunView`); nothing is specific to a workflow.
 */

export const RUN_STEP_STATUSES = [
  "queued",
  "running",
  "needs_input",
  "completed",
  "failed",
  "cancelled",
  "interrupted",
] as const;
export type RunStepStatus = (typeof RUN_STEP_STATUSES)[number];

export type RunViewPhase =
  "starting" | "running" | "needs_input" | "completed" | "failed" | "cancelled" | "interrupted";

export interface RunViewAgent {
  id: string;
  name: string;
  description: string;
}

export interface RunViewStep {
  id: string;
  /** The step's own name (the workflow's step title), shown under its marker in the pipeline. */
  label: string;
  /** The agents that perform the step; empty for steps that are not agent steps. */
  agents: RunViewAgent[];
  status: RunStepStatus;
  /** The step failed and is running again because the run was resumed. */
  isRetrying?: boolean;
  /** Final or elapsed time when known; a running step with only `startedAtMs` is timed by the view. */
  durationMs: number | null;
  startedAtMs: number | null;
  /** A short preview of what the step produced; null when the step reported nothing to preview. */
  summary: string | null;
  /** The step's type in the workflow (`agent`, `tool`, `condition`, …); absent when unknown. */
  kind?: string;
}

export interface RunView {
  runId: string;
  /** A short, readable reference for the run, e.g. "EX-7F3A21" (shown in the logs dialog); empty while the run is still starting. */
  displayId: string;
  workflowName: string;
  /** The published workflow version the run executes; absent until the backend reports it. */
  workflowVersion?: number;
  /** The workflow's token limit; absent when it has none or the definition is not read yet. */
  tokenLimit?: number;
  phase: RunViewPhase;
  /** A cancel request was accepted and the run has not stopped yet. */
  isCancelling: boolean;
  sourceDocuments: string[];
  /**
   * Where the step list comes from: the workflow's definition (`loaded`), still being read
   * (`loading`: no steps are shown yet), or unreadable (`unavailable`: only the steps the run
   * reports are shown, named after their ids).
   */
  stepsSource: "loading" | "loaded" | "unavailable";
  startedAtMs: number | null;
  endedAtMs: number | null;
  steps: RunViewStep[];
  completedCount: number;
  /** The step the run is working on, waiting at or stopped at; null before it starts and after it ends cleanly. */
  currentStep: RunViewStep | null;
  /** Tool calls waiting for a person's approval (only while the run waits for one). */
  approvals: RunApprovalState;
  /** Questions agents asked a person (only while the run waits for an answer). */
  inputs: RunInputState;
}
