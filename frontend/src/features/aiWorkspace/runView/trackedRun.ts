import type { JournalEntry, RunReference, RunSnapshot } from "../types";

/** One step of the workflow as the run view needs it. */
export interface DefinitionStep {
  id: string;
  label: string;
  /** Ids of the agents that perform the step (several when they run in parallel). */
  agentIds: string[];
  /** The workflow variable that receives the step's reply; "" when none is set. */
  outputVariable: string;
  /** The step's type in the workflow (`agent`, `tool`, `condition`, `orchestration`, …). */
  kind?: string;
}

export interface DefinitionAgent {
  id: string;
  name: string;
  description: string;
}

export interface RunDefinition {
  steps: DefinitionStep[];
  agents: DefinitionAgent[];
  /** The workflow's own token limit (`maxTokens`); null or absent when it has none. */
  maxTokens?: number | null;
}

/**
 * A request that has been sent but not yet accepted as a run by the backend. The workflow's
 * steps are read at once, so the view can show them (all queued) while the run starts.
 */
export interface PendingRun {
  workflowName: string;
  definitionStatus: "loading" | "loaded" | "failed";
  definition: RunDefinition | null;
  sourceDocuments: string[];
  startedAtMs: number;
}

/**
 * The backend run being followed, as Redux state: plain, serializable facts. The view model is
 * computed from it (`deriveRunView`), never stored.
 */
export interface TrackedRun {
  reference: RunReference;
  workflowName: string;
  definitionStatus: "loading" | "loaded" | "failed";
  definition: RunDefinition | null;
  snapshot: RunSnapshot | null;
  /** Every journal entry read so far, ordered by sequence. */
  journal: JournalEntry[];
  startedAtMs: number;
  sourceDocuments: string[];
  /** `requested` while a cancel is in flight; `failed` when the backend refused it. */
  cancel: "idle" | "requested" | "failed";
  /** Approval requests this browser has decided, until the journal records the decisions. */
  decidedApprovalIds: string[];
  /** Questions this browser has answered, until the journal records the answers. */
  answeredInputIds: string[];
}
