import type { JournalEntry } from "../types";
import { readEndedRequestIds } from "./endedAttemptRequests";

/**
 * A question an agent asked a person through its built-in `ask_human` function (run status
 * `AwaitingInput`). The journal records it as `HumanInputRequested` (data: inputId, agentId,
 * question, optional context and options) and the answer as `HumanInputProvided`.
 */
export interface PendingInputRequest {
  inputId: string;
  agentId: string;
  /** The workflow step the agent is performing, when the request names it. */
  stepId: string;
  question: string;
  /** Why the agent is asking; "" when it gave no context. */
  context: string;
  /** Answers the agent suggests; the person may pick one or write their own. Empty when none. */
  options: string[];
  /** More than one option may be picked (the request says so, or its question asks "up to N"). */
  allowsMultiple: boolean;
  /** How many options may be picked at most; null when the request sets no limit. */
  maxSelections: number | null;
  /** The person may write their own answer; false when only an offered option is accepted. */
  allowsText: boolean;
}

export interface RunInputState {
  /** Questions waiting for an answer, oldest first (agents running in parallel may each ask). */
  pending: PendingInputRequest[];
  /** A question of this run has been answered: a wait after it is the backend resuming the agent. */
  hasAnswered: boolean;
}

export const NO_INPUT_REQUESTS: RunInputState = { pending: [], hasAnswered: false };

function isRequest(entry: JournalEntry): boolean {
  return /input.*request/i.test(entry.type);
}

function isAnswer(entry: JournalEntry): boolean {
  return /input.*(provid|answer|receiv|submit)/i.test(entry.type);
}

/** An option as text: a string, or an object's label / value / text. */
function toOptionText(option: unknown): string {
  if (typeof option === "string") return option.trim();
  if (typeof option === "number" || typeof option === "boolean") return String(option);
  if (option && typeof option === "object") {
    const { label, value, text } = option as Record<string, unknown>;
    return toOptionText(label ?? value ?? text ?? "");
  }
  return "";
}

/**
 * The suggested answers of a request. The journal keeps a list as JSON (`["Yes","No"]`); a plain
 * string is read one option per line. Blanks and repeats are dropped.
 */
export function readInputOptions(rawOptions: string | undefined): string[] {
  const text = rawOptions?.trim() ?? "";
  if (!text) return [];
  let options: unknown[];
  try {
    const parsed: unknown = JSON.parse(text);
    options = Array.isArray(parsed) ? parsed : [parsed];
  } catch {
    options = text.split("\n");
  }
  return [...new Set(options.map(toOptionText).filter(Boolean))];
}

function readCount(text: string | undefined): number | null {
  const count = Number.parseInt(text ?? "", 10);
  return Number.isFinite(count) && count > 0 ? count : null;
}

/**
 * Whether several options may be picked, and how many. The backend sends `allowMultiple` ("true"
 * or "false") and `maxSelections` from the agent's `ask_human` call; an event without the flag
 * falls back to what its question asks ("choose up to 2", "select all that apply").
 */
export function readSelectionRule(
  data: Record<string, string>,
  question: string,
): Pick<PendingInputRequest, "allowsMultiple" | "maxSelections"> {
  const fieldMax = readCount(data.maxSelections);
  const flag = data.allowMultiple?.trim().toLowerCase();
  if (flag === "true" || flag === "false") {
    const allowsMultiple = flag === "true";
    return { allowsMultiple, maxSelections: allowsMultiple ? fieldMax : null };
  }
  const askedMax = readCount(
    /(?:choose|select|pick)\s+(?:up\s+to|at\s+most|max(?:imum)?\s+(?:of\s+)?)\s*(\d+)/i.exec(
      question,
    )?.[1],
  );
  const maxSelections = fieldMax ?? askedMax;
  const allowsMultiple =
    (maxSelections !== null && maxSelections > 1) ||
    /(?:all\s+that\s+apply|one\s+or\s+more|any\s+that\s+apply)/i.test(question);
  return { allowsMultiple, maxSelections: allowsMultiple ? maxSelections : null };
}

/**
 * A person's answer to a question: the options they picked, and anything they wrote (a custom
 * answer, or more context). The backend checks the picks were offered and within the limit.
 */
export interface InputAnswer {
  selectedOptions: string[];
  response: string;
  /**
   * Documents attached to the answer. They are ingested first; the answer then lists their names
   * and ids for the agent's `rag_search` (they are never sent with the answer itself).
   */
  files?: readonly File[];
}

/** An answer and the question it answers (`inputId` null: the oldest open one). */
export interface QuestionAnswer {
  inputId: string | null;
  answer: InputAnswer;
}

/** An answer that is only text (and documents), e.g. a reply typed in the message box. */
export function toTextAnswer(response: string, files: readonly File[] = []): InputAnswer {
  return { selectedOptions: [], response, files };
}

/**
 * The run's questions as its journal records them. A question counts as answered once the journal
 * records the answer, or once this browser has sent one (`answeredInputIds`), so it is not asked
 * again while the backend catches up. One from an attempt that has ended is not asked either.
 */
export function readRunInputRequests(
  journal: readonly JournalEntry[],
  answeredInputIds: readonly string[] = [],
): RunInputState {
  const answered = new Set(answeredInputIds);
  const requests: PendingInputRequest[] = [];
  for (const entry of journal) {
    const inputId = entry.data.inputId;
    if (!inputId) continue;
    if (isAnswer(entry)) {
      answered.add(inputId);
    } else if (isRequest(entry)) {
      const question = entry.data.question?.trim() ?? "";
      const options = readInputOptions(entry.data.options);
      requests.push({
        inputId,
        agentId: entry.data.agentId ?? "",
        stepId: entry.data.stepId ?? "",
        question,
        context: entry.data.context?.trim() ?? "",
        options,
        // Only a question with options can be limited to them.
        allowsText: options.length === 0 || entry.data.allowText !== "false",
        ...(options.length > 0
          ? readSelectionRule(entry.data, question)
          : { allowsMultiple: false, maxSelections: null }),
      });
    }
  }
  const ended = readEndedRequestIds(journal, "inputId");
  return {
    pending: requests.filter(
      (request) => !answered.has(request.inputId) && !ended.has(request.inputId),
    ),
    hasAnswered: requests.some((request) => answered.has(request.inputId)),
  };
}
