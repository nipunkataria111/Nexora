import type { PendingApproval } from "../approvals/runApprovals";
import type { PendingInputRequest } from "./runInputRequests";

/** Where a reply is shown: the activity entry of the agent it went to, when known. */
interface ResponsePlacement {
  /**
   * The key of the agent's activity entry at the time (`AgentActivity.key`), so a reply stays
   * with that step when the workflow uses the agent again later; "" when there was none.
   */
  activityKey?: string;
}

/** What a person told a waiting agent: a decision on a tool call, or an answer to a question. */
export type HumanResponse = ResponsePlacement &
  (
    | {
        kind: "approval";
        /** The approval request's id. */
        id: string;
        agentId: string;
        toolName: string;
        approved: boolean;
        /** The person approved every tool call of the run, this one included. */
        approveAllForRun?: boolean;
        comment: string;
      }
    | {
        kind: "input";
        /** The question's id. */
        id: string;
        agentId: string;
        question: string;
        /** The options the person picked; empty when they only wrote an answer. */
        selectedOptions: string[];
        /** What they wrote; "" when they only picked options. */
        answer: string;
        /** Names of the documents attached to the answer. */
        documents: string[];
      }
  );

/** A request still waiting for a person, with the name of the agent that made it. */
export type NamedApproval = PendingApproval & { agentName: string };
export type NamedInputRequest = PendingInputRequest & { agentName: string };
