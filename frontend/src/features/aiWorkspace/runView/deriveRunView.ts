import { NO_APPROVALS, readRunApprovals } from "../approvals/runApprovals";
import { NO_INPUT_REQUESTS, readRunInputRequests } from "../humanInput/runInputRequests";
import { toRunPhase } from "../services/workflowRunExecutor";
import type { JournalEntry } from "../types";
import type { DefinitionStep, PendingRun, RunDefinition, TrackedRun } from "./trackedRun";
import type {
  RunStepStatus,
  RunView,
  RunViewAgent,
  RunViewPhase,
  RunViewStep,
} from "./runViewTypes";

const SUMMARY_MAX_LENGTH = 140;
const DISPLAY_ID_LENGTH = 6;

interface StepEvents {
  startedAtMs?: number;
  /** Set once a completion event exists; NaN when the event carried no usable timestamp. */
  completedAtMs?: number;
  hasFailed: boolean;
  /** The step failed and was resumed (`RunResumed`, or started again after `StepFailed`). */
  isRetried?: boolean;
  state: Record<string, string>;
}

function parseTimestamp(timestamp: string | undefined): number | undefined {
  if (!timestamp) return undefined;
  const parsedTime = Date.parse(timestamp);
  return Number.isNaN(parsedTime) ? undefined : parsedTime;
}

function readPhase(status: string | undefined): RunViewPhase {
  if (!status) return "running";
  try {
    switch (toRunPhase(status)) {
      case "completed":
        return "completed";
      case "failed":
        return "failed";
      case "cancelled":
        return "cancelled";
      case "interrupted":
        return "interrupted";
      case "awaiting_approval":
      case "awaiting_input":
        return "needs_input";
      case "in_progress":
        return "running";
    }
  } catch {
    // A status this build does not know is shown as still working rather than guessed at.
    return "running";
  }
}

function parseState(rawState: string | undefined): Record<string, string> {
  if (!rawState) return {};
  try {
    const parsed: unknown = JSON.parse(rawState);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return {};
    const state: Record<string, string> = {};
    Object.entries(parsed).forEach(([name, value]) => {
      if (typeof value === "string" && value.trim()) state[name] = value.trim();
    });
    return state;
  } catch {
    return {};
  }
}

/** Groups journal entries that name a step by what happened to it. Event names are matched loosely. */
function readStepEvents(journal: readonly JournalEntry[]): {
  byStepId: Map<string, StepEvents>;
  runStartedAtMs: number | undefined;
} {
  const byStepId = new Map<string, StepEvents>();
  let runStartedAtMs: number | undefined;
  for (const entry of journal) {
    const eventName = entry.type.toLowerCase();
    const entryTime = parseTimestamp(entry.timestamp);
    if (eventName === "runstarted") runStartedAtMs ??= entryTime;
    const stepId = entry.data.stepId;
    if (!stepId) continue;
    const events = byStepId.get(stepId) ?? { hasFailed: false, state: {} };
    if (eventName.includes("resumed") || (eventName.includes("started") && events.hasFailed)) {
      // A resumed run retries its failed step: it is working again, timed from the retry.
      if (events.hasFailed || events.isRetried) events.startedAtMs = entryTime;
      events.hasFailed = false;
      events.isRetried = true;
    } else if (eventName.includes("started")) {
      events.startedAtMs ??= entryTime;
    } else if (eventName.includes("completed")) {
      events.completedAtMs = entryTime ?? Number.NaN;
      events.state = parseState(entry.data.state);
    } else if (eventName.includes("failed")) {
      events.hasFailed = true;
    }
    byStepId.set(stepId, events);
  }
  return { byStepId, runStartedAtMs };
}

/** The first line of a step's output, shortened, as a one-line preview. */
function toSummary(outputText: string | undefined): string | null {
  const firstLine = outputText
    ?.split("\n")
    .map((line) => line.trim())
    .find(Boolean);
  if (!firstLine) return null;
  return firstLine.length > SUMMARY_MAX_LENGTH
    ? `${firstLine.slice(0, SUMMARY_MAX_LENGTH - 1).trimEnd()}…`
    : firstLine;
}

/** "EX-" and the first characters of the run's id, e.g. "EX-7F3A21". */
export function toDisplayId(runId: string): string {
  const compactId = runId
    .replace(/[^a-z0-9]/gi, "")
    .slice(0, DISPLAY_ID_LENGTH)
    .toUpperCase();
  return compactId ? `EX-${compactId}` : "EX";
}

function listDefinitionSteps(
  tracked: TrackedRun,
  seenStepIds: readonly string[],
): DefinitionStep[] {
  const definedSteps = tracked.definition?.steps ?? [];
  // A loaded definition is the list of steps. Ids the run reports that it does not list are not
  // steps of this workflow, so they are not shown as rows.
  if (definedSteps.length > 0) return definedSteps;
  // Without a definition (it could not be loaded) the steps the run reports are shown, named after their id.
  const knownIds = new Set<string>();
  const extraIds = [...seenStepIds, tracked.snapshot?.currentStep ?? ""].filter(
    (stepId, position, ids) => stepId && !knownIds.has(stepId) && ids.indexOf(stepId) === position,
  );
  return [
    ...definedSteps,
    ...extraIds.map((stepId) => ({ id: stepId, label: stepId, agentIds: [], outputVariable: "" })),
  ];
}

/** The agents that perform a step; one the definition does not list is shown by its id. */
function resolveStepAgents(
  definitionStep: DefinitionStep,
  agentsById: ReadonlyMap<string, RunViewAgent>,
): RunViewAgent[] {
  return definitionStep.agentIds.map(
    (agentId) => agentsById.get(agentId) ?? { id: agentId, name: agentId, description: "" },
  );
}

function indexAgents(definition: RunDefinition | null): Map<string, RunViewAgent> {
  return new Map((definition?.agents ?? []).map((agent) => [agent.id, agent]));
}

function statusOfCurrentStep(phase: RunViewPhase): RunStepStatus {
  switch (phase) {
    case "needs_input":
      return "needs_input";
    case "failed":
      return "failed";
    case "cancelled":
      return "cancelled";
    case "interrupted":
      return "interrupted";
    default:
      return "running";
  }
}

/** Where a definition's steps come from, as the view reports it. */
function toStepsSource(definitionStatus: TrackedRun["definitionStatus"]): RunView["stepsSource"] {
  switch (definitionStatus) {
    case "loading":
      return "loading";
    case "failed":
      return "unavailable";
    case "loaded":
      return "loaded";
  }
}

function tokenLimitOf(definition: RunDefinition | null): { tokenLimit?: number } {
  const limit = definition?.maxTokens;
  return limit !== null && limit !== undefined && limit > 0 ? { tokenLimit: limit } : {};
}

/**
 * What the view shows between sending a request and the backend accepting it as a run: the
 * workflow's steps, all queued, with their agents. There is no run reference or time to show yet.
 */
export function derivePendingRunView(pending: PendingRun): RunView {
  const agentsById = indexAgents(pending.definition);
  return {
    runId: "",
    displayId: "",
    workflowName: pending.workflowName,
    phase: "starting",
    isCancelling: false,
    sourceDocuments: pending.sourceDocuments,
    stepsSource: toStepsSource(pending.definitionStatus),
    startedAtMs: pending.startedAtMs,
    endedAtMs: null,
    steps: (pending.definition?.steps ?? []).map((definitionStep) => ({
      id: definitionStep.id,
      label: definitionStep.label,
      agents: resolveStepAgents(definitionStep, agentsById),
      status: "queued",
      durationMs: null,
      startedAtMs: null,
      summary: null,
      ...(definitionStep.kind ? { kind: definitionStep.kind } : {}),
    })),
    ...tokenLimitOf(pending.definition),
    completedCount: 0,
    currentStep: null,
    approvals: NO_APPROVALS,
    inputs: NO_INPUT_REQUESTS,
  };
}

/**
 * Builds what the execution view shows from the tracked backend run. Step status comes from the
 * run's `currentStep` and its journal; times come from journal timestamps. When the journal does
 * not describe steps at all, a completed run shows every step completed and a running one shows
 * only the current step, because nothing more is known.
 */
export function deriveRunView(tracked: TrackedRun): RunView {
  const { snapshot, journal } = tracked;
  const phase = readPhase(snapshot?.status);
  const { byStepId, runStartedAtMs } = readStepEvents(journal);
  const definitionSteps = listDefinitionSteps(tracked, [...byStepId.keys()]);
  const currentStepId = snapshot?.currentStep ?? null;
  const journalDescribesSteps = [...byStepId.values()].some(
    (events) => events.startedAtMs !== undefined || events.completedAtMs !== undefined,
  );
  const agentsById = indexAgents(tracked.definition);
  const runStartMs = parseTimestamp(snapshot?.createdAt) ?? runStartedAtMs ?? tracked.startedAtMs;

  let previousCompletedAtMs: number = runStartMs;
  let hasRunningStep = false;
  const steps: RunViewStep[] = definitionSteps.map((definitionStep) => {
    const events = byStepId.get(definitionStep.id);
    const completedAtMs =
      events?.completedAtMs !== undefined && !Number.isNaN(events.completedAtMs)
        ? events.completedAtMs
        : undefined;
    const isCompleted =
      events?.completedAtMs !== undefined ||
      (phase === "completed" && !journalDescribesSteps && !events?.hasFailed);

    // A run working again after a step failed (its resume was accepted) is retrying that step.
    const isRetrying =
      !isCompleted && phase === "running" && (events?.hasFailed || events?.isRetried);
    let status: RunStepStatus = "queued";
    if (isRetrying) status = "running";
    else if (events?.hasFailed) status = "failed";
    else if (isCompleted) status = "completed";
    else if (definitionStep.id === currentStepId) status = statusOfCurrentStep(phase);
    else if (events?.startedAtMs !== undefined && phase === "running") status = "running";
    if (status === "running") hasRunningStep = true;

    const startedAtMs = events?.startedAtMs ?? previousCompletedAtMs;
    const step: RunViewStep = {
      id: definitionStep.id,
      label: definitionStep.label,
      agents: resolveStepAgents(definitionStep, agentsById),
      status,
      ...(isRetrying ? { isRetrying: true } : {}),
      durationMs:
        status === "completed" && completedAtMs !== undefined
          ? Math.max(0, completedAtMs - startedAtMs)
          : null,
      startedAtMs: status === "running" ? startedAtMs : null,
      summary:
        status === "completed" && definitionStep.outputVariable
          ? toSummary(events?.state[definitionStep.outputVariable])
          : null,
      ...(definitionStep.kind ? { kind: definitionStep.kind } : {}),
    };
    if (completedAtMs !== undefined) {
      previousCompletedAtMs = Math.max(previousCompletedAtMs, completedAtMs);
    }
    return step;
  });

  // The backend named no current step: the run is working on the first step after those done.
  if (phase === "running" && !hasRunningStep) {
    const firstQueuedIndex = steps.findIndex((step) => step.status === "queued");
    if (firstQueuedIndex !== -1) {
      steps[firstQueuedIndex] = {
        ...steps[firstQueuedIndex],
        status: "running",
        startedAtMs: previousCompletedAtMs,
      };
    }
  }

  const isTerminal = phase === "completed" || phase === "failed" || phase === "cancelled";
  const lastJournalTime = journal.reduce<number | undefined>((latest, entry) => {
    const entryTime = parseTimestamp(entry.timestamp);
    return entryTime !== undefined && (latest === undefined || entryTime > latest)
      ? entryTime
      : latest;
  }, undefined);

  return {
    runId: tracked.reference.runId,
    displayId: toDisplayId(tracked.reference.runId),
    workflowName: tracked.workflowName,
    ...(snapshot?.workflowVersion ? { workflowVersion: snapshot.workflowVersion } : {}),
    ...tokenLimitOf(tracked.definition),
    phase,
    isCancelling: snapshot?.status.toLowerCase() === "cancelling" || tracked.cancel === "requested",
    sourceDocuments: tracked.sourceDocuments,
    stepsSource: toStepsSource(tracked.definitionStatus),
    startedAtMs: runStartMs,
    endedAtMs: isTerminal ? (parseTimestamp(snapshot?.updatedAt) ?? lastJournalTime ?? null) : null,
    steps,
    completedCount: steps.filter((step) => step.status === "completed").length,
    currentStep:
      steps.find((step) => step.status !== "queued" && step.status !== "completed") ?? null,
    approvals:
      phase === "needs_input"
        ? readRunApprovals(journal, tracked.decidedApprovalIds)
        : NO_APPROVALS,
    inputs:
      phase === "needs_input"
        ? readRunInputRequests(journal, tracked.answeredInputIds)
        : NO_INPUT_REQUESTS,
  };
}
