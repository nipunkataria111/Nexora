import type { PendingApproval } from "../approvals/runApprovals";
import type { HumanResponse } from "../humanInput/humanResponses";
import type { DocumentProgress } from "../documents/documentPipeline";
import type { ActivityEvent } from "../liveActivity/runActivity";
import type { RequirementsResult } from "../results/requirementsResult";
import type { RunView } from "../runView/runViewTypes";
import type { ConversationMessage } from "../types";

/** The content of one agent card in the conversation. */
export interface AgentCardData {
  /** Who is speaking: the assistant, or the agent a step belongs to. */
  label: string;
  /** Adds the "Needs Input" marker to the card header and the warning border. */
  needsInput?: boolean;
  /** Replaces the marker's "Needs Input" text, e.g. "Needs Approval". */
  flagLabel?: string;
  /** The paragraphs are what the person is asked for: shown in bold. */
  isQuestion?: boolean;
  /** `error` colours the text; used for a run that stopped. */
  tone?: "default" | "error";
  paragraphs: string[];
  /** A highlighted note, e.g. what the source document does not say. */
  note?: string;
  /** A quoted restatement of what the person asked, shown in a soft box. */
  quote?: string;
  /** A muted closing line, e.g. a confirmation of what was answered. */
  footnote?: string;
}

/** The answer box of a question: it is pending until it is answered. */
export interface InputFormData {
  /** Text to start the answer box with (a fixture can show a drafted answer). */
  initialAnswer?: string;
  /** Answers the agent suggests, offered as choices above the answer box. */
  options?: readonly string[];
  /** Several of the options may be picked, up to `maxSelections` when set. */
  allowsMultiple?: boolean;
  maxSelections?: number | null;
  /** False when only an offered option is accepted. */
  allowsText?: boolean;
}

export type AssistantMessage = Extract<ConversationMessage, { kind: "assistant" }>;

/** What the footer under a run's documents says about the run that produced them. */
export interface ExecutionMeta {
  runId: string;
  workflowName: string;
  workflowVersion: number | null;
  totalTokens: number | null;
  tokenLimit: number | null;
}

/** Everything the conversation can show, in order. Built by `buildThread`; rendered by `ChatThread`. */
export type ThreadItem =
  | { kind: "user"; id: string; text: string; fileNames: string[] }
  | { kind: "agent"; id: string; card: AgentCardData }
  | { kind: "event"; id: string; text: string }
  | { kind: "working"; id: string; text: string }
  /** The attached documents being made searchable before the run starts. */
  | { kind: "documents"; id: string; documents: readonly DocumentProgress[] }
  /** A question an agent asked a person (`inputId` is null on the simulated fixtures). */
  | {
      kind: "input_request";
      id: string;
      inputId: string | null;
      card: AgentCardData;
      form: InputFormData | null;
    }
  /** A tool call the run paused on until a person approves or rejects it. */
  | { kind: "approval_request"; id: string; card: AgentCardData; approval: PendingApproval }
  /**
   * The workflow's outcome message: its text, retry or resume, and generated files. `request` is
   * what the person typed for the run (the first agent's input in its recorded activity).
   */
  | {
      kind: "outcome";
      id: string;
      message: AssistantMessage;
      request: string;
      /** The run behind the message, when it is a workflow's result: for its documents' footer. */
      execution: ExecutionMeta | null;
    }
  /**
   * A run as one collapsible card under the message that started it: its steps, status and
   * usage, updated as the run's events arrive. `events` is the run's streamed activity, which
   * is kept with the outcome message once the run is over.
   */
  | {
      kind: "execution";
      id: string;
      run: RunView;
      /** The run on screen: the one that can be cancelled from its card. */
      isActive: boolean;
      events: readonly ActivityEvent[];
      /** What the event source is doing while it has nothing to show. */
      note: string | null;
      request: string;
      /** Decisions and answers already given, shown with their agent. */
      responses: readonly HumanResponse[];
    }
  /** What a finished run did, written by the model and kept with the run: read by the run's id when it is shown. */
  | { kind: "execution_summary"; id: string; runId: string }
  | { kind: "result"; id: string; result: RequirementsResult };
