import type { ActivityEvent } from "./liveActivity/runActivity";
import type { HumanResponse } from "./humanInput/humanResponses";

/** Task kinds the workspace can recognise in a natural-language request. */
export const WORKFLOW_INTENTS = [
  "analyze_prd",
  "analyze_fsd",
  "analyze_requirements",
  "create_user_stories",
  "generate_test_cases",
  "generate_jira_backlog",
] as const;
export type WorkflowIntent = (typeof WORKFLOW_INTENTS)[number];

// ---------- Human-in-the-loop ----------

export const APPROVAL_DECISIONS = ["approve", "request_changes", "reject"] as const;
export type ApprovalDecision = (typeof APPROVAL_DECISIONS)[number];

/** Configures a step that pauses the run until a person decides how to proceed. */
export interface ApprovalConfig {
  /** Why a person has to look at this step, shown on the approval card. */
  reason: string;
  /** One or two sentences on what the step produced. */
  summary: string;
  /** The produced output in reviewable form; empty when there is nothing to review. */
  outputPreview: string[];
  /** The decisions the person may choose from. */
  decisions: ApprovalDecision[];
}

/** A pending approval. `revision` is 0 for the first request and rises after each change request. */
export interface ApprovalRequest extends ApprovalConfig {
  revision: number;
}

/**
 * One pass of human review on a step: what was asked and, once answered, what the person decided.
 * A step's rounds, in order, are its review history; only the last can still be pending.
 */
export interface ReviewRound {
  request: ApprovalRequest;
  decision: ApprovalDecision | null;
  comment: string | null;
}

// ---------- Workflows and agents ----------

export interface WorkspaceAgent {
  id: string;
  name: string;
  /** One sentence on what the agent is responsible for. */
  responsibility: string;
}

export interface WorkflowStepDefinition {
  id: string;
  name: string;
  description: string;
  agentId: string;
  /** How long the step takes in a simulated run. Real runs report their own durations. */
  simulatedDurationMs: number;
  /** Concise result shown once the step completes. */
  resultPreview: string;
  /** Present when the step needs a person's approval before the run continues. */
  approval?: ApprovalConfig;
}

export interface WorkflowMetric {
  label: string;
  value: number;
}

/** Something in the result a person should look at, such as ambiguous requirements. */
export interface AttentionItem {
  id: string;
  /** Label for the action that shows the affected items, e.g. "Review requirements". */
  reviewLabel: string;
  /** What was found, e.g. "3 requirements need clarification". */
  title: string;
  count: number;
  explanation: string;
  /** The affected items (e.g. requirement IDs with the problem), shown when the user reviews them. */
  affectedItems: string[];
}

/** A generated output. `preview` is its actual content, so only deliverables with content exist here. */
export interface Deliverable {
  id: string;
  name: string;
  description: string;
  preview: string[];
}

export interface WorkflowOutputSummary {
  /** e.g. "PRD Analysis Complete". */
  title: string;
  /** Short executive summary of the outcome. */
  summary: string;
  metrics: WorkflowMetric[];
  attention: AttentionItem[];
  deliverables: Deliverable[];
  /** Tasks that naturally follow this one, offered as next steps. */
  followUpIntents: WorkflowIntent[];
}

export interface WorkflowDefinition {
  id: string;
  name: string;
  description: string;
  /** Every task the workflow fulfils. A combined workflow lists several. */
  intents: WorkflowIntent[];
  /** The agents assigned to the workflow's steps, without duplicates. */
  agents: WorkspaceAgent[];
  steps: WorkflowStepDefinition[];
  outputs: WorkflowOutputSummary;
}

// ---------- Attachments ----------

/** A file the user attached. Only metadata is kept; the file itself never leaves the browser here. */
export interface ChatAttachment {
  id: string;
  name: string;
  sizeBytes: number;
  mimeType: string;
  /** An object URL for files the browser can preview (images, PDFs, text); null otherwise. */
  previewUrl: string | null;
}

/** What the platform needs to know about an attachment to act on it. */
export type AttachmentSummary = Pick<ChatAttachment, "id" | "name" | "sizeBytes" | "mimeType">;

/** What the user sent in one turn. */
export interface SubmitPayload {
  text: string;
  attachments: ChatAttachment[];
}

// ---------- Interpretation ----------

export type IntentConfidence = "high" | "medium";

export interface IntentClassification {
  intents: WorkflowIntent[];
  /** Null when nothing in the request could be matched to a known task. */
  confidence: IntentConfidence | null;
}

export interface InterpretRequestInput {
  request: string;
  attachments: AttachmentSummary[];
  projectId: string | null;
  projectName: string | null;
}

export type RequestInterpretation =
  | {
      status: "matched";
      workflow: WorkflowDefinition;
      confidence: IntentConfidence;
      /** Why this workflow was chosen, shown to the user in the conversation. */
      rationale: string;
    }
  | {
      status: "needs_clarification";
      message: string;
      /** Tasks the user can pick from to continue. */
      suggestedIntents: WorkflowIntent[];
    };

// ---------- Execution ----------

export const STEP_STATUSES = [
  "pending",
  "running",
  "awaiting_approval",
  "completed",
  "failed",
] as const;
export type StepStatus = (typeof STEP_STATUSES)[number];

export type RunStatus = "running" | "awaiting_approval" | "completed" | "failed";

export interface StepExecution {
  stepId: string;
  status: StepStatus;
  durationSeconds: number | null;
  resultPreview: string | null;
  errorMessage: string | null;
  /** Review history for a step that needed approval, oldest first; empty otherwise. */
  reviews: ReviewRound[];
}

export interface ExecutionRun {
  id: string;
  request: string;
  workflow: WorkflowDefinition;
  status: RunStatus;
  /** Starts at 1 and increases each time the user retries after a failure. */
  attempt: number;
  /** Names of the files the user attached to the request; empty when none were. */
  sourceDocuments: string[];
  /** Same order as `workflow.steps`. */
  steps: StepExecution[];
}

export interface StartRunInput {
  runId: string;
  workflow: WorkflowDefinition;
  request: string;
  /** Index of the first step to execute; later than 0 when retrying after a failure. */
  fromStepIndex: number;
  attempt: number;
}

export interface ResolveApprovalInput {
  runId: string;
  stepId: string;
  decision: ApprovalDecision;
  /** Required feedback for `request_changes`; optional otherwise. */
  comment: string | null;
}

export type RunEvent =
  | { type: "step_started"; runId: string; stepId: string }
  | {
      type: "step_completed";
      runId: string;
      stepId: string;
      durationSeconds: number;
      resultPreview: string;
    }
  | { type: "approval_requested"; runId: string; stepId: string; request: ApprovalRequest }
  | { type: "step_failed"; runId: string; stepId: string; errorMessage: string }
  | { type: "run_completed"; runId: string };

export interface RunHandle {
  cancel: () => void;
}

export type RunEventListener = (event: RunEvent) => void;

// ---------- Workflow run API ----------

/** A run as the backend reports it. `status` is the backend's own word, e.g. "Running". */
export interface RunSnapshot {
  id: string;
  status: string;
  currentStep: string | null;
  /** ISO timestamps from `RunResponse`; absent when the backend did not send them. */
  createdAt?: string;
  updatedAt?: string;
  /**
   * Whether the backend can continue the run from the step it stopped at (`RunResponse.canResume`).
   * Absent when the backend did not send it, which is never read as "can resume".
   */
  canResume?: boolean;
  /** The backend's code for why the run can or cannot be resumed (`run.configuration_changed`, …). */
  resumeReason?: string;
  /** The failure code the run's journal recorded last (`provider.http.504`, …). */
  failureCode?: string;
  /** The published version of the workflow the run executes (`RunResponse.workflowVersion`). */
  workflowVersion?: number;
}

/** One entry of a run's append-only journal. `data` holds the string fields the backend recorded. */
export interface JournalEntry {
  sequence: number;
  type: string;
  /** ISO timestamp of the event; absent when the backend did not send one. */
  timestamp?: string;
  data: Record<string, string>;
}

/** A file a run produced or received. `key` is its path in the run, e.g. "generated/report.pptx". */
export interface ArtifactSummary {
  id: string;
  key: string;
  /** The backend's media type for the file; empty when it did not report one. */
  contentType: string;
  sizeBytes: number;
  /** True while the file was written by a run that did not finish. */
  partial: boolean;
}

/** Identifies a run on the backend: runs live inside a project. */
export interface RunReference {
  projectId: string;
  runId: string;
}

/** The files a run generated, offered for download from the message that reports the run. */
export interface RunFiles {
  run: RunReference;
  files: ArtifactSummary[];
}

// ---------- Conversation ----------

export interface QuickAction {
  id: string;
  label: string;
  intent: WorkflowIntent;
  /** `{project}` is replaced with the active project's name. */
  promptTemplate: string;
}

export type ConversationMessage =
  | { id: string; kind: "user"; text: string; attachments: ChatAttachment[] }
  | {
      id: string;
      kind: "assistant";
      text: string;
      tone: "default" | "error";
      /** Tasks offered as buttons, used when the request needs clarification. */
      suggestedIntents: WorkflowIntent[];
      /** The turn to resend when the failure was transient. */
      retryPayload: SubmitPayload | null;
      /** True when `text` is what a workflow run produced, as opposed to a notice or an error. */
      isWorkflowOutput?: boolean;
      /** The run whose final document this message shows: the document it can be saved to Knowledge from. */
      outputRun?: RunReference;
      /** Set while an interrupted run can be resumed from this message. */
      resume?: RunReference;
      /** Files the run generated. */
      generatedFiles?: RunFiles;
      /** What the run's agents did, as streamed while it executed. */
      activity?: ActivityEvent[];
      /** What the person told the run's agents while it waited (decisions and answers). */
      humanResponses?: HumanResponse[];
    }
  | { id: string; kind: "execution"; runId: string }
  | { id: string; kind: "result"; runId: string }
  /** The live progress of a backend run (events, questions, working indicator), shown in place. */
  | { id: string; kind: "run_activity"; runId: string };
