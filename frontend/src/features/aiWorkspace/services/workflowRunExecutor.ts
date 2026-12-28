import { AppError, reportError, toAppError } from "../../../errors";
import { abortableSleep } from "../../../utils/abortableSleep";
import { isObject } from "../../../utils/guards";
import {
  fetchRun,
  fetchRunArtifacts,
  fetchRunJournal,
  resumeRun,
  startRun,
  type StartRunRequest,
} from "../api/runsApi";
import {
  changedStateValues,
  formatStateValues,
  readStateValues,
} from "../liveActivity/runActivity";
import type { ArtifactSummary, JournalEntry, RunReference, RunSnapshot } from "../types";
import { describeAccountFailure } from "./accountRuns";
import { describeNotResumable } from "./runResume";

export const RUN_POLL_INTERVAL_MS = 2_000;
/** While the server cannot be reached the poll backs off up to this delay; it never gives up. */
export const RUN_POLL_MAX_BACKOFF_MS = 30_000;
const JOURNAL_PAGE_SIZE = 500;
const UPLOADED_ARTIFACT_PREFIX = "uploads/";

export const NO_OUTPUT_MESSAGE =
  "The workflow finished but returned no output. Check that each agent step has an output variable and that the agent's model is set up, then run it again.";
export const GENERATED_FILES_MESSAGE = "The workflow generated files.";
export const ARTIFACTS_UNAVAILABLE_NOTE = "The list of generated files couldn't be loaded.";
export const NOT_CANCELLED_NOTE = "The workflow was not cancelled and may still be running.";

/** What a finished run came to. Transport and contract failures are thrown as `AppError` instead. */
export type RunOutcome =
  | {
      kind: "result";
      run: RunReference;
      text: string;
      artifacts: ArtifactSummary[];
    }
  | {
      kind: "stopped";
      run: RunReference;
      message: string;
      /** A new run may be started with the same request; false while this run may still be working. */
      canRetry: boolean;
      /**
       * The backend says the run can be continued with `resumeWorkflowRun` (the same run, from the
       * step it stopped at). It can be offered together with a retry, which starts a new run.
       */
      canResume: boolean;
      artifacts: ArtifactSummary[];
    };

/** What a status poll learned, plus journal entries delivered while the run is active. */
export interface RunProgressUpdate {
  snapshot: RunSnapshot;
  journal: JournalEntry[];
}

export interface ExecuteRunOptions {
  pollIntervalMs?: number;
  maxBackoffMs?: number;
  /** Replaceable so tests need not wait in real time; rejects when `signal` aborts. */
  sleep?: (delayMs: number, signal: AbortSignal) => Promise<void>;
  /** Called once the backend has accepted a new run, before any polling. */
  onStarted?: (run: RunSnapshot) => void;
  /**
   * Called with every state the poll observes so callers can reflect waiting and terminal status.
   */
  onProgress?: (update: RunProgressUpdate) => void;
  /** Called once the run exists on the backend (started or resumed), before it is followed. */
  onRunStarted?: (run: RunReference) => void;
  /** Receives new journal entries while following the run, and the complete journal at outcome. */
  onJournal?: (journal: readonly JournalEntry[]) => void;
  /** Receives journal updates during polling without treating them as live stream events. */
  onJournalProgress?: (journal: readonly JournalEntry[]) => void;
  /** A step's name (the workflow's step title) for messages; the step's id when not given. */
  stepName?: (stepId: string) => string;
}

export type RunPhase =
  | "in_progress"
  | "completed"
  | "failed"
  | "cancelled"
  | "interrupted"
  | "awaiting_approval"
  | "awaiting_input";

/** Backend `RunStatus` names, compared case-insensitively. */
const RUN_PHASES: Readonly<Record<string, RunPhase>> = {
  pending: "in_progress",
  running: "in_progress",
  cancelling: "in_progress",
  completed: "completed",
  succeeded: "completed",
  failed: "failed",
  cancelled: "cancelled",
  interrupted: "interrupted",
  awaitingapproval: "awaiting_approval",
  awaitinginput: "awaiting_input",
};

/**
 * A run that can still go on: working, or paused until a person approves a tool call or answers
 * an agent's question (the view asks for it; the backend then continues the same run).
 */
function isOngoing(
  phase: RunPhase,
): phase is "in_progress" | "awaiting_approval" | "awaiting_input" {
  return phase === "in_progress" || phase === "awaiting_approval" || phase === "awaiting_input";
}

export function toRunPhase(status: string): RunPhase {
  const phase = RUN_PHASES[status.toLowerCase()];
  if (!phase) {
    throw new AppError("UNKNOWN_ERROR", `The server reported an unknown run status "${status}".`);
  }
  return phase;
}

/** Pages through the append-only journal until the server has nothing after the last entry read. */
async function readWholeJournal(
  projectId: string,
  runId: string,
  signal: AbortSignal,
): Promise<JournalEntry[]> {
  const entries: JournalEntry[] = [];
  let afterSequence = 0;
  for (;;) {
    const page = await fetchRunJournal(projectId, runId, afterSequence, JOURNAL_PAGE_SIZE, signal);
    entries.push(...page);
    // The server may cap `limit`, so a short page does not mean the end; an empty one does.
    const lastSequence = page.at(-1)?.sequence;
    if (lastSequence === undefined || lastSequence <= afterSequence) return entries;
    afterSequence = lastSequence;
  }
}

/** Reads journal entries written after a sequence already seen. */
async function readJournalAfter(
  projectId: string,
  runId: string,
  afterSequence: number,
  signal: AbortSignal,
): Promise<JournalEntry[]> {
  const entries: JournalEntry[] = [];
  for (;;) {
    const page = await fetchRunJournal(projectId, runId, afterSequence, JOURNAL_PAGE_SIZE, signal);
    entries.push(...page);
    const lastSequence = page.at(-1)?.sequence;
    if (lastSequence === undefined || lastSequence <= afterSequence) return entries;
    afterSequence = lastSequence;
  }
}

function findLastEntry(
  journal: readonly JournalEntry[],
  matches: (entry: JournalEntry) => boolean,
): JournalEntry | undefined {
  return [...journal].reverse().find(matches);
}

/** A step's `state`: the workflow's variables (text values) as the step left them. */
function parseStepState(entry: JournalEntry): Record<string, string> {
  let parsedState: unknown;
  try {
    parsedState = JSON.parse(entry.data.state);
  } catch (parseError) {
    throw new AppError(
      "UNKNOWN_ERROR",
      "Received an invalid run result from the server.",
      parseError,
    );
  }
  const values = isObject(parsedState) ? readStateValues(parsedState) : null;
  if (!values) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid run result from the server.");
  }
  return values;
}

/**
 * The output of the last step that wrote any: the variables its completion added or changed. A
 * step's state also holds every earlier step's variables, which are not part of the answer.
 */
function readLastStepOutput(journal: readonly JournalEntry[]): string {
  let knownState: Record<string, string> = {};
  let lastOutput: Record<string, string> = {};
  for (const entry of journal) {
    if (!entry.data.state) continue;
    const isCompletion = entry.type === "StepCompleted";
    let state: Record<string, string>;
    try {
      state = parseStepState(entry);
    } catch (thrownError) {
      // Only a completion carries the result; another event's unreadable state is skipped.
      if (isCompletion) throw thrownError;
      continue;
    }
    if (isCompletion) {
      const written = changedStateValues(knownState, state);
      if (Object.keys(written).length > 0) lastOutput = written;
    }
    knownState = { ...knownState, ...state };
  }
  return formatStateValues(lastOutput);
}

interface ArtifactListing {
  files: ArtifactSummary[];
  /** Why the list is missing, when it could not be read. */
  unavailableNote: string | null;
}

/**
 * Files the person sent in are artifacts too; only what the run generated is a result. A run
 * that cannot list its files still has an outcome, so a failure here is reported, not thrown.
 */
async function listGeneratedFiles(
  { projectId, runId }: RunReference,
  signal: AbortSignal,
): Promise<ArtifactListing> {
  try {
    const artifacts = await fetchRunArtifacts(projectId, runId, signal);
    return {
      files: artifacts.filter((file) => !file.key.startsWith(UPLOADED_ARTIFACT_PREFIX)),
      unavailableNote: null,
    };
  } catch (thrownError) {
    if (signal.aborted) throw thrownError;
    reportError(toAppError(thrownError), { action: "aiWorkspace/readRunArtifacts" });
    return { files: [], unavailableNote: ARTIFACTS_UNAVAILABLE_NOTE };
  }
}

async function collectResult(
  run: RunReference,
  signal: AbortSignal,
  onJournal: ExecuteRunOptions["onJournal"],
): Promise<RunOutcome> {
  const [journal, listing] = await Promise.all([
    readWholeJournal(run.projectId, run.runId, signal),
    listGeneratedFiles(run, signal),
  ]);
  onJournal?.(journal);
  const sections: string[] = [];
  const stateText = readLastStepOutput(journal);
  if (stateText) sections.push(stateText);
  else if (listing.files.length > 0) sections.push(GENERATED_FILES_MESSAGE);
  if (listing.unavailableNote) sections.push(listing.unavailableNote);
  return {
    kind: "result",
    run,
    text: sections.join("\n\n") || NO_OUTPUT_MESSAGE,
    artifacts: listing.files,
  };
}

/**
 * What the journal says about a run that stopped early. It is read to explain the stop, so a
 * failure to read it must not replace the fact that the run stopped.
 */
async function readJournalForReport(
  run: RunReference,
  signal: AbortSignal,
): Promise<JournalEntry[]> {
  try {
    return await readWholeJournal(run.projectId, run.runId, signal);
  } catch (thrownError) {
    if (signal.aborted) throw thrownError;
    reportError(toAppError(thrownError), { action: "aiWorkspace/readRunJournal" });
    return [];
  }
}

/** Output that steps completed before the run stopped, when the journal holds any. */
function describePartialOutput(journal: readonly JournalEntry[]): string {
  try {
    const stateText = readLastStepOutput(journal);
    return stateText ? `Output so far:\n${stateText}` : "";
  } catch (thrownError) {
    reportError(toAppError(thrownError), { action: "aiWorkspace/readPartialOutput" });
    return "";
  }
}

/**
 * Failure codes of a model provider's gateway errors, as the journal records them
 * (`provider.http.504`). They only change the wording of the message; whether the run can be
 * resumed is the backend's `canResume`.
 */
const RESUMABLE_PROVIDER_FAILURE = /^provider\.http\.(502|503|504)$/i;

const PROVIDER_FAILURE_WORDING: Readonly<Record<string, string>> = {
  "502": "returned an error",
  "503": "was unavailable",
  "504": "timed out",
};

/** The failure the journal recorded last: its code, what the backend says about it, and its step. */
function readFailure(
  journal: readonly JournalEntry[],
  snapshot: RunSnapshot,
): { code: string; message: string; stepId: string } {
  const runFailed = findLastEntry(journal, (entry) => entry.type === "RunFailed");
  const stepFailed = findLastEntry(journal, (entry) => entry.type === "StepFailed");
  const codeOf = (entry: JournalEntry | undefined) =>
    entry?.data.code || entry?.data.errorCode || "";
  return {
    code: codeOf(runFailed) || codeOf(stepFailed),
    // The backend explains the failures it knows (a loop or round limit, an unusable model answer).
    message: runFailed?.data.message || "",
    stepId: snapshot.currentStep || runFailed?.data.stepId || stepFailed?.data.stepId || "",
  };
}

/** Whether a failure code is a provider 502/503/504 (used for wording only). */
export function isResumableProviderFailure(code: string): boolean {
  return RESUMABLE_PROVIDER_FAILURE.test(code.trim());
}

async function describeStoppedRun(
  phase: Exclude<RunPhase, "in_progress" | "completed" | "awaiting_approval" | "awaiting_input">,
  snapshot: RunSnapshot,
  run: RunReference,
  signal: AbortSignal,
  { onJournal, stepName = (stepId) => stepId }: ExecuteRunOptions,
): Promise<RunOutcome> {
  const [journal, listing] = await Promise.all([
    readJournalForReport(run, signal),
    listGeneratedFiles(run, signal),
  ]);
  onJournal?.(journal);
  const failure = readFailure(journal, snapshot);
  const name = failure.stepId ? stepName(failure.stepId) : "";
  const atStep = name ? ` at step "${name}"` : "";
  // The backend decides whether a stopped run can be continued; its answer is never second-guessed
  // from the failure, and a backend that does not say is read as "no".
  const canBeContinued = phase === "failed" || phase === "interrupted";
  const canResume = canBeContinued && snapshot.canResume === true;
  const isProviderFailure = phase === "failed" && isResumableProviderFailure(failure.code);
  const providerStatus = failure.code.trim().slice(-3);
  const failedHeadline = [
    `The workflow failed${failure.code ? ` (${failure.code})` : ""}${atStep}.`,
    failure.message,
  ]
    .filter(Boolean)
    .join(" ");
  // Resuming doesn't ask the agent again after such a stop, so a new run is what is advised.
  const accountAdvice = phase === "failed" ? describeAccountFailure(failure.code) : "";
  const headline = {
    failed: accountAdvice
      ? `${failedHeadline} ${accountAdvice}`
      : canResume && isProviderFailure
        ? `The model provider ${PROVIDER_FAILURE_WORDING[providerStatus]} during ${name || "the workflow"}. Your completed work is saved. Resume to retry ${name ? `${name} ` : "the failed step "}from where it stopped, or try again to start over.`
        : canResume
          ? `${failedHeadline} Your completed work is saved. Resume to continue from where it stopped, or try again to start over.`
          : failedHeadline,
    interrupted: canResume
      ? `The workflow was interrupted${atStep}. Resume it to continue from where it stopped.`
      : `The workflow was interrupted${atStep}.`,
    cancelled: "The workflow was cancelled before it finished.",
  }[phase];
  // Why the backend won't continue it, when it said (a run it never described stays unexplained).
  const notResumableNote =
    canBeContinued && !canResume && snapshot.resumeReason
      ? describeNotResumable(snapshot.resumeReason)
      : "";
  const message = [
    [headline, notResumableNote].filter(Boolean).join(" "),
    describePartialOutput(journal),
    listing.unavailableNote,
  ]
    .filter(Boolean)
    .join("\n\n");
  return {
    kind: "stopped",
    run,
    message,
    // A failed run can be started again from scratch even when it can also be resumed; an
    // interrupted one only when it cannot be resumed.
    canRetry: phase === "failed" || !canResume,
    canResume,
    artifacts: listing.files,
  };
}

type ProgressReporter = (snapshot: RunSnapshot) => Promise<void>;

/** Reports status snapshots and journal entries while a run is active. */
function createProgressReporter(
  signal: AbortSignal,
  onProgress: ((update: RunProgressUpdate) => void) | undefined,
): ProgressReporter | null {
  if (!onProgress) return null;
  return async (snapshot) => {
    if (signal.aborted) return;
    onProgress({ snapshot, journal: [] });
  };
}

function isTransient(error: unknown): boolean {
  return (
    error instanceof AppError && (error.code === "NETWORK_ERROR" || error.code === "SERVER_ERROR")
  );
}

/**
 * Polls until the run has ended. There is deliberately no deadline: agent work (and a person's
 * approval) takes as long as it takes, and the wait ends only on a terminal status, a
 * non-transient error or `signal`. Requests never overlap (each is awaited before the
 * next delay starts), and transient failures are retried with a growing delay.
 */
async function pollUntilTerminal(
  { projectId, runId }: RunReference,
  initial: RunSnapshot | null,
  signal: AbortSignal,
  {
    pollIntervalMs,
    maxBackoffMs,
    sleep,
  }: Required<Pick<ExecuteRunOptions, "pollIntervalMs" | "maxBackoffMs" | "sleep">>,
  reportProgress: ProgressReporter | null,
  onJournalProgress: ExecuteRunOptions["onJournalProgress"],
): Promise<RunSnapshot> {
  let latest = initial;
  let consecutiveFailures = 0;
  let lastJournalSequence = 0;
  const reportNewJournal = async () => {
    if (!onJournalProgress) return;
    try {
      const entries = await readJournalAfter(projectId, runId, lastJournalSequence, signal);
      if (entries.length === 0) return;
      lastJournalSequence = entries[entries.length - 1].sequence;
      onJournalProgress(entries);
    } catch (error) {
      // Journal reads provide live detail; status polling remains authoritative if they fail.
      if (!signal.aborted) {
        reportError(toAppError(error), { action: "aiWorkspace/readRunJournal" });
      }
    }
  };
  if (latest && reportProgress) await reportProgress(latest);
  await reportNewJournal();
  while (!latest || isOngoing(toRunPhase(latest.status))) {
    const delayMs = Math.min(pollIntervalMs * 2 ** consecutiveFailures, maxBackoffMs);
    await sleep(delayMs, signal);
    try {
      // No body means the server has nothing new to report; the last known state stands.
      latest = (await fetchRun(projectId, runId, signal)) ?? latest;
      consecutiveFailures = 0;
      if (latest && reportProgress) await reportProgress(latest);
      await reportNewJournal();
    } catch (thrownError) {
      if (signal.aborted || !isTransient(thrownError)) throw thrownError;
      // One report per outage, not one per attempt.
      if (consecutiveFailures === 0) {
        reportError(toAppError(thrownError), { action: "aiWorkspace/pollRun" });
      }
      consecutiveFailures += 1;
    }
  }
  return latest;
}

/** Follows a run that exists on the backend to its end and reads what it produced. */
async function followRun(
  run: RunReference,
  initial: RunSnapshot | null,
  signal: AbortSignal,
  options: ExecuteRunOptions,
): Promise<RunOutcome> {
  let finalSnapshot: RunSnapshot;
  try {
    finalSnapshot = await pollUntilTerminal(
      run,
      initial,
      signal,
      {
        pollIntervalMs: options.pollIntervalMs ?? RUN_POLL_INTERVAL_MS,
        maxBackoffMs: options.maxBackoffMs ?? RUN_POLL_MAX_BACKOFF_MS,
        sleep: options.sleep ?? abortableSleep,
      },
      createProgressReporter(signal, options.onProgress),
      options.onJournalProgress,
    );
  } catch (thrownError) {
    if (signal.aborted) throw thrownError;
    // The run exists and is not known to have ended, so this must not offer to start another.
    const error = toAppError(thrownError);
    reportError(error, { action: "aiWorkspace/followRun" });
    return {
      kind: "stopped",
      run,
      message: `${error.message} ${NOT_CANCELLED_NOTE}`,
      canRetry: false,
      canResume: false,
      artifacts: [],
    };
  }

  const phase = toRunPhase(finalSnapshot.status);
  if (phase === "completed") return collectResult(run, signal, options.onJournal);
  if (isOngoing(phase)) {
    throw new AppError("UNKNOWN_ERROR", "The run ended in an unexpected state.");
  }
  return describeStoppedRun(phase, finalSnapshot, run, signal, options);
}

/**
 * Starts a run and follows it to the end, then reads its result. This is a wait for the outcome;
 * live progress is followed separately (`liveActivity/`) from `onRunStarted`.
 */
export async function executeWorkflowRun(
  request: StartRunRequest,
  signal: AbortSignal,
  options: ExecuteRunOptions = {},
): Promise<RunOutcome> {
  const started = await startRun(request, signal);
  const run = { projectId: request.projectId, runId: started.id };
  options.onStarted?.(started);
  options.onRunStarted?.(run);
  return followRun(run, started, signal, options);
}

/**
 * Follows a run that already exists (e.g. one that was waiting for a person and has since been
 * cancelled) until it reaches a terminal status, then reads what it produced.
 */
export async function followWorkflowRun(
  run: RunReference,
  signal: AbortSignal,
  options: ExecuteRunOptions = {},
  /** The run's state when it was just read: followed from there, without waiting to read it again. */
  latest: RunSnapshot | null = null,
): Promise<RunOutcome> {
  return followRun(run, latest, signal, options);
}

/**
 * Continues a stopped run that the backend says can be resumed (the same run, not a new one: the
 * backend continues from the step it stopped at, with the state completed steps left), and follows
 * it to the end. A failure of the resume request itself is thrown; the run is then as it was.
 * A 202 without a body shows the run as pending until the first poll.
 */
export async function resumeWorkflowRun(
  run: RunReference,
  signal: AbortSignal,
  options: ExecuteRunOptions = {},
): Promise<RunOutcome> {
  const resumed = await resumeRun(run.projectId, run.runId, signal);
  options.onRunStarted?.(run);
  return followRun(
    run,
    resumed ?? { id: run.runId, status: "Pending", currentStep: null },
    signal,
    options,
  );
}
