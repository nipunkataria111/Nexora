/** One row of `GET /projects/{id}/workflows/{id}/runs` (`WorkflowRunHistoryResponse`). */
export interface WorkflowRun {
  id: string;
  /** The backend's run status as sent ("Completed", "Failed", …); free text, so never an enum. */
  status: string;
  /** Who started the run; "" when the backend did not say. */
  runBy: string;
  /** The starter's display name when the backend sends one (`runByName`); "" until it does. */
  runByName: string;
  /** The agent the run is attributed to; "" when the backend did not say. */
  agent: string;
  currentStep: string;
  /** Null when the backend sent no usable `duration`. */
  durationSeconds: number | null;
  createdAt: string | null;
  updatedAt: string | null;
  /** The backend's verdict on resuming the run (`canResume`); false when it did not say. */
  canResume: boolean;
  /** The backend's code for why the run can or cannot be resumed ("run.configuration_changed"); "" if none. */
  resumeReason: string;
  /** The code of the failure that stopped the run (`provider.http.504`); "" when none. */
  failureCode: string;
}

/** One entry of a run's append-only journal (`JournalResponse`). */
export interface JournalEvent {
  sequence: number;
  type: string;
  timestamp: string | null;
  /** The backend's string fields for this event; its keys depend on `type`. */
  data: Record<string, string>;
}

export type JournalStepStatus = "completed" | "failed" | "running" | "skipped" | "incomplete";

/** A workflow variable read or written by a step, with the step that last wrote it. */
export interface JournalVariable {
  key: string;
  /**
   * What to call the variable on screen. A step's own result key (`<stepId>_result`) is named
   * after the step ("Result of Market Researcher"); other keys are shown as they are.
   */
  label: string;
  value: string;
  /** The earlier step that produced `value`; null for values that were there from the start. */
  producedBy: { position: number; name: string } | null;
}

/** Tokens a step's agent(s) used, from `StepCompleted.data.tokenUsage`. */
export interface JournalTokenUsage {
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
}

/** A tool or skill the backend listed for a step. */
export interface JournalReference {
  id: string;
  name: string;
}

/** A journal field this screen has no dedicated place for, shown as recorded. */
export interface JournalField {
  key: string;
  value: string;
}

export interface JournalToolCall {
  toolId: string;
  /** The tool's name, from the event or the step's tool list; "" until it is known. */
  name: string;
  status: "running" | "completed" | "failed";
  /** The backend's error code for a failed call. */
  error: string;
}

export interface JournalArtifact {
  artifactId: string;
  /** File name or path in the run, whichever the backend reported. */
  name: string;
  contentType: string;
}

export interface JournalStepError {
  code: string;
  message: string;
}

export interface JournalStep {
  /** Unique per occurrence: a step that runs twice (resume, loop) appears twice. */
  key: string;
  /** 1-based order of appearance in the journal. */
  position: number;
  stepId: string;
  /** Agent name(s) when the step ran agents; otherwise the step id. */
  name: string;
  /** The step's declared type ("Agent", "Tool", …); "" when not journaled. */
  stepType: string;
  agentNames: string[];
  status: JournalStepStatus;
  startedAt: string | null;
  endedAt: string | null;
  durationSeconds: number | null;
  /** Workflow variables available when the step started. */
  input: JournalVariable[];
  /** Workflow variables this step added or changed. */
  output: JournalVariable[];
  toolCalls: JournalToolCall[];
  artifacts: JournalArtifact[];
  error: JournalStepError | null;
  /** Null when the backend did not report usage for the step (non-agent steps, older backend). */
  tokenUsage: JournalTokenUsage | null;
  /** What was sent to the agent(s), one text per agent; empty when the backend did not record it. */
  agentInput: string[];
  /** What the agent(s) returned, one text per agent; empty when not recorded. */
  agentOutput: string[];
  /** Tools and skills the backend listed for the step. */
  tools: JournalReference[];
  skills: JournalReference[];
  /** How long the agent call took; null when not recorded. */
  executionSeconds: number | null;
  /** Recorded fields none of the above covers, so nothing the backend sends is hidden. */
  otherFields: JournalField[];
  /** Every journal event of the step, in order, including types this screen does not know. */
  events: JournalEvent[];
}

export interface JournalFailure {
  code: string;
  message: string;
  stepName: string;
}

/** One piece of the run's final output, labelled by the agent (or variable) that wrote it. */
export interface RunOutputItem {
  label: string;
  text: string;
}

/** What the whole run ended with, read from the journal: the last step's result, not every step's. */
export interface RunOutput {
  /** The last step's output; more than one item only when parallel agents each returned text. */
  items: RunOutputItem[];
  /** Files created by any step of the run. */
  artifacts: JournalArtifact[];
}

/** A document attached to the run's request (listed in its instruction for `rag_search`). */
export interface RunRequestDocument {
  name: string;
  documentId: string;
}

/** What the run was asked to do: the person's prompt and the documents attached to it. */
export interface RunRequest {
  prompt: string;
  documents: RunRequestDocument[];
}

/** A journal read as a run: its steps in order, plus the events that belong to no step. */
export interface RunJournalModel {
  /** The run's prompt and attached documents; null when the journal does not record them. */
  request: RunRequest | null;
  steps: JournalStep[];
  output: RunOutput;
  /** Run-level events (started, resumed, cancelled, failed, …) and events with no open step. */
  runEvents: JournalEvent[];
  failure: JournalFailure | null;
  /** Sum over the steps that reported usage; null when none did. */
  tokenUsage: JournalTokenUsage | null;
  startedAt: string | null;
  endedAt: string | null;
  eventCount: number;
}
