import { isObject } from "../../../utils/guards";

/**
 * Live activity of a workflow run, as the backend streams it (RabbitMQ `nexus.agent-information`):
 * `{ eventId, eventType, runId, projectId, sequence, occurredAt, data: {...}, correlationId }`.
 *
 * Only `StepCompleted` (data: stepId, agentId, agentName, state) is known for certain, so event
 * types are classified by meaning ("ToolCallStarted", "ToolInvoked" and "ToolCalled" are all a
 * tool call starting) and anything unrecognised is still kept and shown as a generic line.
 *
 * Tool calls may also arrive as a list on any event (`data.toolCalls`, an array or a JSON string,
 * or inside a step's `state`): each entry's name, status, arguments, result, error and duration
 * are read under the usual names.
 */

export type ActivityKind =
  | "run_started"
  | "run_completed"
  | "run_failed"
  | "run_cancelled"
  | "run_interrupted"
  | "awaiting_approval"
  | "approval_decided"
  | "awaiting_input"
  | "input_provided"
  | "step_started"
  | "step_completed"
  | "step_failed"
  | "tool_started"
  | "tool_completed"
  | "tool_failed"
  | "skill_used"
  | "other";

export interface ActivityEvent {
  /** `eventId`, or one built from the run and sequence when the event has none. */
  id: string;
  sequence: number | null;
  /** The backend's own name for the event, e.g. "StepCompleted". */
  eventType: string;
  kind: ActivityKind;
  occurredAt: string;
  runId: string;
  stepId: string;
  agentId: string;
  agentName: string;
  toolName: string;
  /** Ties a tool call's start to its result when the backend sends one. */
  toolCallId: string;
  skillName: string;
  /** An error, reason or message the event carries. */
  detail: string;
  /** What a completed step produced (its output variable, or all of them). */
  output: string;
  /** What a step's agent was given, when the event says. */
  input: string;
  /** The backend says `input` is exactly what the step received (`exactInput`). */
  hasExactInput?: boolean;
  /**
   * The workflow variables a step event's `state` holds, or null when it has none. The state keeps
   * every earlier step's variables too, so a step's own output is what changed in it.
   */
  state: Record<string, string> | null;
  /** The step reported its output in its own field, not only in `state`. */
  hasOwnOutput: boolean;
  /** Arguments and result of a single tool event. */
  toolArguments: string;
  toolResult: string;
  /** Tool calls the event lists (`data.toolCalls`). */
  toolCalls: ToolCallRecord[];
  /** Tokens the event reports (`usage`, `tokenUsage` or flat token counts), or null. */
  usage: TokenUsage | null;
  /** Time taken the event reports (`durationMs`, a .NET TimeSpan `duration`, …), or null. */
  durationMs: number | null;
  /** The model the event names, or "". */
  model: string;
}

/** Token counts; null where the backend didn't give one. */
export interface TokenUsage {
  inputTokens: number | null;
  outputTokens: number | null;
  totalTokens: number | null;
}

/** One tool call as an event lists it. Empty or null fields weren't given. */
export interface ToolCallRecord {
  id: string;
  name: string;
  status: ActivityStatus;
  /** Pretty-printed when the backend sends an object. */
  arguments: string;
  result: string;
  error: string;
  durationMs: number | null;
}

const KIND_PATTERNS: ReadonlyArray<[RegExp, ActivityKind]> = [
  // `ApprovalAutoApproved`: the run's tool calls were all approved, so the backend approved this one.
  [/approv.*(decid|grant|denied|reject|resolv|auto)/i, "approval_decided"],
  [/input.*(provid|answer|receiv|submit)/i, "input_provided"],
  [/input.*request|ask.?human/i, "awaiting_input"],
  [/approv|await/i, "awaiting_approval"],
  [/tool.*(fail|error|reject|denied|timeout)/i, "tool_failed"],
  [/tool.*(complet|succe|finish|result|return|respon|end|done)/i, "tool_completed"],
  [/tool/i, "tool_started"],
  [/skill/i, "skill_used"],
  [/(step|agent|node|task).*(fail|error)/i, "step_failed"],
  [/(step|agent|node|task).*(complet|succe|finish|end|done)/i, "step_completed"],
  [/(step|agent|node|task).*(start|begin|running|progress|dispatch|execut|invok)/i, "step_started"],
  [/run.*(fail|error)/i, "run_failed"],
  [/run.*cancel/i, "run_cancelled"],
  [/run.*interrupt/i, "run_interrupted"],
  [/run.*(complet|succe|finish|end|done)/i, "run_completed"],
  [/run.*(start|creat|queue|begin|resum)/i, "run_started"],
];

export function classifyEventType(eventType: string): ActivityKind {
  return KIND_PATTERNS.find(([pattern]) => pattern.test(eventType))?.[1] ?? "other";
}

/**
 * Text the backend JSON-encoded once more (`"\"# Q\\u0026A\\r\\n…\""`) as the text it holds, so
 * markdown renders instead of showing quotes and escape sequences.
 */
export function decodeEncodedText(text: string): string {
  let decoded = text.trim();
  // Twice at most: a value encoded twice over still reads.
  for (let pass = 0; pass < 2 && decoded.length >= 2; pass += 1) {
    if (!decoded.startsWith('"') || !decoded.endsWith('"')) break;
    try {
      const parsed: unknown = JSON.parse(decoded);
      if (typeof parsed !== "string") break;
      decoded = parsed.trim();
    } catch {
      break;
    }
  }
  return decoded;
}

function readText(source: Record<string, unknown>, keys: readonly string[]): string {
  for (const key of keys) {
    const value = source[key];
    if (typeof value === "string" && value.trim()) return decodeEncodedText(value);
    if (typeof value === "number") return String(value);
  }
  return "";
}

/** A value as display text: strings as they are, objects as indented JSON. */
function toDisplayText(value: unknown): string {
  if (value === undefined || value === null) return "";
  if (typeof value === "string") return decodeEncodedText(value);
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return "";
  }
}

function readDisplayText(source: Record<string, unknown>, keys: readonly string[]): string {
  for (const key of keys) {
    const text = toDisplayText(source[key]);
    if (text) return text;
  }
  return "";
}

/** JSON sent as a string is read as the value it holds. */
function parseIfJson(value: unknown): unknown {
  if (typeof value !== "string") return value;
  const trimmed = value.trim();
  if (!trimmed.startsWith("[") && !trimmed.startsWith("{")) return value;
  try {
    return JSON.parse(trimmed);
  } catch {
    return value;
  }
}

function readToolStatus(entry: Record<string, unknown>): ActivityStatus {
  if (entry.success === false || entry.error || entry.errorMessage) return "failed";
  const status = readText(entry, ["status", "state", "outcome"]);
  if (/fail|error|reject|denied|timeout|cancel/i.test(status)) return "failed";
  if (/run|progress|pending|start|call|invok/i.test(status)) return "running";
  return "completed";
}

function readToolCallRecord(entry: unknown, index: number): ToolCallRecord | null {
  if (!isObject(entry)) return null;
  const fn = isObject(entry.function) ? entry.function : {};
  const name =
    readText(entry, ["name", "toolName", "tool", "toolId", "functionName"]) ||
    readText(fn, ["name"]);
  if (!name) return null;
  return {
    id: readText(entry, ["id", "toolCallId", "callId", "invocationId"]) || `${name}-${index + 1}`,
    name,
    status: readToolStatus(entry),
    arguments:
      readDisplayText(entry, ["arguments", "args", "input", "parameters", "request"]) ||
      readDisplayText(fn, ["arguments"]),
    result: readDisplayText(entry, ["result", "output", "response", "content"]),
    error: readText(entry, ["error", "errorMessage", "reason"]),
    durationMs: readDuration(entry),
  };
}

function readNumber(source: Record<string, unknown>, keys: readonly string[]): number | null {
  for (const key of keys) {
    const value = source[key];
    const number = typeof value === "string" && value.trim() ? Number(value) : value;
    if (typeof number === "number" && Number.isFinite(number)) return number;
  }
  return null;
}

/** "00:01:02.5000000" or "1.02:03:04" (.NET TimeSpan) or "PT1M2.5S" (ISO 8601) in ms; null otherwise. */
function parseDurationText(text: string): number | null {
  const timeSpan = /^(?:(\d+)\.)?(\d{1,2}):(\d{2}):(\d{2}(?:\.\d+)?)$/.exec(text.trim());
  if (timeSpan) {
    const [, days = "0", hours, minutes, seconds] = timeSpan;
    return (
      ((Number(days) * 24 + Number(hours)) * 60 + Number(minutes)) * 60_000 + Number(seconds) * 1000
    );
  }
  const iso = /^PT(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?$/i.exec(
    text.trim(),
  );
  if (iso && (iso[1] || iso[2] || iso[3])) {
    const [, hours = "0", minutes = "0", seconds = "0"] = iso;
    return (Number(hours) * 60 + Number(minutes)) * 60_000 + Number(seconds) * 1000;
  }
  return null;
}

const DURATION_MS_KEYS = [
  "durationMs",
  "elapsedMs",
  "latencyMs",
  "executionTimeMs",
  "timeTakenMs",
  "duration_ms",
  "elapsed_ms",
  "latency_ms",
];
const DURATION_SECONDS_KEYS = ["durationSeconds", "elapsedSeconds", "duration_seconds"];
/** Numbers under these names are taken as ms; text may be a TimeSpan or ISO duration. */
const DURATION_KEYS = ["duration", "elapsed", "timeTaken", "executionTime", "latency"];

/** Time taken, in ms, under any of the usual names; null when none is given. */
function readDuration(source: Record<string, unknown>): number | null {
  const ms = readNumber(source, DURATION_MS_KEYS);
  if (ms !== null) return ms;
  const seconds = readNumber(source, DURATION_SECONDS_KEYS);
  if (seconds !== null) return seconds * 1000;
  for (const key of DURATION_KEYS) {
    const value = source[key];
    if (typeof value === "number" && Number.isFinite(value)) return value;
    if (typeof value === "string" && value.trim()) {
      const parsed = Number.isFinite(Number(value)) ? Number(value) : parseDurationText(value);
      if (parsed !== null) return parsed;
    }
  }
  return null;
}

const INPUT_TOKEN_KEYS = [
  "inputTokens",
  "promptTokens",
  "input_tokens",
  "prompt_tokens",
  "inputTokenCount",
  "promptTokenCount",
];
const OUTPUT_TOKEN_KEYS = [
  "outputTokens",
  "completionTokens",
  "output_tokens",
  "completion_tokens",
  "outputTokenCount",
  "completionTokenCount",
];
const TOTAL_TOKEN_KEYS = ["totalTokens", "total_tokens", "totalTokenCount", "tokenCount", "tokens"];
const USAGE_KEYS = ["usage", "tokenUsage", "token_usage", "tokens", "usageDetails"];

function readTokenCounts(source: Record<string, unknown>): TokenUsage | null {
  const inputTokens = readNumber(source, INPUT_TOKEN_KEYS);
  const outputTokens = readNumber(source, OUTPUT_TOKEN_KEYS);
  let totalTokens = readNumber(source, TOTAL_TOKEN_KEYS);
  if (inputTokens === null && outputTokens === null && totalTokens === null) return null;
  if (totalTokens === null && inputTokens !== null && outputTokens !== null) {
    totalTokens = inputTokens + outputTokens;
  }
  return { inputTokens, outputTokens, totalTokens };
}

/** The objects an event's details may be in: its data, and the step's parsed `state`. */
function detailSources(data: Record<string, unknown>): Record<string, unknown>[] {
  const state = parseIfJson(data.state);
  return isObject(state) ? [data, state] : [data];
}

/** Tokens reported on the event: a usage object (or JSON string), or flat token counts. */
function readUsage(data: Record<string, unknown>): TokenUsage | null {
  for (const source of detailSources(data)) {
    for (const key of USAGE_KEYS) {
      const nested = parseIfJson(source[key]);
      if (isObject(nested)) {
        const usage = readTokenCounts(nested);
        if (usage) return usage;
      }
    }
    const usage = readTokenCounts(source);
    if (usage) return usage;
  }
  return null;
}

function readEventDuration(data: Record<string, unknown>): number | null {
  for (const source of detailSources(data)) {
    const duration = readDuration(source);
    if (duration !== null) return duration;
    const usage = parseIfJson(source.usage);
    if (isObject(usage)) {
      const usageDuration = readDuration(usage);
      if (usageDuration !== null) return usageDuration;
    }
  }
  return null;
}

function readModel(data: Record<string, unknown>): string {
  for (const source of detailSources(data)) {
    const model = readText(source, ["model", "modelId", "modelName", "deployment"]);
    if (model) return model;
  }
  return "";
}

/** Adds token counts; a count stays null only if no side has it. */
export function addTokenUsage(
  left: TokenUsage | null,
  right: TokenUsage | null,
): TokenUsage | null {
  if (!left || !right) return left ?? right;
  const add = (first: number | null, second: number | null) =>
    first === null && second === null ? null : (first ?? 0) + (second ?? 0);
  return {
    inputTokens: add(left.inputTokens, right.inputTokens),
    outputTokens: add(left.outputTokens, right.outputTokens),
    totalTokens: add(left.totalTokens, right.totalTokens),
  };
}

/** Tool calls listed on the event, or inside the step's state. */
function readToolCalls(data: Record<string, unknown>): ToolCallRecord[] {
  const state = parseIfJson(data.state);
  const sources = [data, isObject(state) ? state : {}];
  for (const source of sources) {
    const raw = parseIfJson(source.toolCalls ?? source.tool_calls ?? source.toolCall);
    const list = Array.isArray(raw) ? raw : raw === undefined ? [] : [raw];
    const calls = list
      .map(readToolCallRecord)
      .filter((call): call is ToolCallRecord => call !== null);
    if (calls.length > 0) return calls;
  }
  return [];
}

const INPUT_KEYS = [
  "input",
  "inputs",
  "agentInput",
  "instruction",
  "instructions",
  "prompt",
  "userMessage",
  "messages",
];

const NOT_OUTPUT_KEYS = new Set([
  "toolCalls",
  "tool_calls",
  "toolCall",
  "model",
  "modelId",
  "modelName",
  "deployment",
  ...USAGE_KEYS,
  ...INPUT_TOKEN_KEYS,
  ...OUTPUT_TOKEN_KEYS,
  ...TOTAL_TOKEN_KEYS,
  ...DURATION_MS_KEYS,
  ...DURATION_SECONDS_KEYS,
  ...DURATION_KEYS,
  ...INPUT_KEYS,
]);

/**
 * What an agent was given, as a step event reports it: an input field on the event or in its
 * state, or else the workflow variables a step started with (its `state` when it starts).
 */
function readInput(data: Record<string, unknown>, kind: ActivityKind): string {
  for (const source of detailSources(data)) {
    const input = readDisplayText(source, INPUT_KEYS);
    if (input) return input;
  }
  if (kind !== "step_started") return "";
  const state = parseIfJson(data.state);
  if (typeof state === "string") return decodeEncodedText(state);
  if (!isObject(state)) return "";
  const values = Object.entries(state).filter(
    (entry): entry is [string, string] =>
      !NOT_OUTPUT_KEYS.has(entry[0]) && typeof entry[1] === "string" && entry[1].trim() !== "",
  );
  if (values.length === 1) return decodeEncodedText(values[0][1]);
  return values.map(([name, value]) => `${name}\n${decodeEncodedText(value)}`).join("\n\n");
}

/**
 * The text values of a step's `state` (a JSON string, or an object, of the workflow's variables),
 * decoded and trimmed; tool calls, usage, timings and the request are left out. Null when there is
 * no state object.
 */
export function readStateValues(state: unknown): Record<string, string> | null {
  const parsed = parseIfJson(state);
  if (!isObject(parsed)) return null;
  const values: Record<string, string> = {};
  for (const [name, value] of Object.entries(parsed)) {
    if (NOT_OUTPUT_KEYS.has(name) || typeof value !== "string") continue;
    const text = decodeEncodedText(value).trim();
    if (text) values[name] = text;
  }
  return values;
}

/** The variables `after` added or changed compared with `before`: what one step wrote. */
export function changedStateValues(
  before: Readonly<Record<string, string>>,
  after: Readonly<Record<string, string>>,
): Record<string, string> {
  return Object.fromEntries(
    Object.entries(after).filter(([name, value]) => before[name] !== value),
  );
}

/** One variable is shown as is; several each under their name. */
export function formatStateValues(values: Readonly<Record<string, string>>): string {
  const entries = Object.entries(values);
  if (entries.length === 1) return entries[0][1];
  return entries.map(([name, value]) => `${name}\n${value}`).join("\n\n");
}

/** A step's `state` is a JSON string of the workflow's variables; its `output` is the agent's answer. */
function readOutput(data: Record<string, unknown>): string {
  const direct = readText(data, ["output", "result"]);
  if (direct) return direct;
  const rawState = data.state;
  let state: unknown = rawState;
  if (typeof rawState === "string") {
    try {
      state = JSON.parse(rawState);
    } catch {
      return decodeEncodedText(rawState);
    }
  }
  if (!isObject(state)) return "";
  const values = Object.entries(state)
    // Tool calls, usage and timings are shown as such, not as output.
    .filter((entry) => !NOT_OUTPUT_KEYS.has(entry[0]))
    .filter(
      (entry): entry is [string, string] => typeof entry[1] === "string" && entry[1].trim() !== "",
    );
  if (values.length === 0) return "";
  const preferred = values.find(([name]) => name === "output");
  if (preferred || values.length === 1) return decodeEncodedText((preferred ?? values[0])[1]);
  return values.map(([name, value]) => `${name}\n${decodeEncodedText(value)}`).join("\n\n");
}

/**
 * An event from its fields, as the stream sends them (`eventId`, `eventType`, `occurredAt`) or as
 * the run journal lists them (`sequence`, `type`, `timestamp`). Null when it isn't a run event.
 */
export function readActivityEvent(raw: unknown, fallbackRunId = ""): ActivityEvent | null {
  if (!isObject(raw)) return null;
  const data = isObject(raw.data) ? raw.data : {};
  const eventType = readText(raw, ["eventType", "type"]);
  const runId = readText(raw, ["runId"]) || readText(data, ["runId"]) || fallbackRunId;
  if (!eventType || !runId) return null;
  const sequence = typeof raw.sequence === "number" ? raw.sequence : null;
  const kind = classifyEventType(eventType);
  const isToolEvent =
    kind === "tool_started" || kind === "tool_completed" || kind === "tool_failed";
  return {
    // The stream's eventId is "<runId>:<sequence>", so the same event read from the journal matches.
    id: readText(raw, ["eventId"]) || `${runId}:${sequence ?? eventType}`,
    sequence,
    eventType,
    kind,
    occurredAt: readText(raw, ["occurredAt", "timestamp"]),
    runId,
    stepId: readText(data, ["stepId"]),
    agentId: readText(data, ["agentId"]),
    agentName: readText(data, ["agentName"]),
    toolName: readText(data, ["toolName", "tool", "toolId", "functionName", "name"]),
    toolCallId: readText(data, ["toolCallId", "callId", "invocationId"]),
    skillName: readText(data, ["skillName", "skill", "skillId"]),
    detail: readText(data, ["error", "errorMessage", "reason", "message", "code", "status"]),
    output: kind === "step_completed" ? readOutput(data) : "",
    input: kind.startsWith("step_") ? readInput(data, kind) : "",
    hasExactInput: String(data.exactInput) === "true" || undefined,
    state: kind.startsWith("step_") ? readStateValues(data.state) : null,
    hasOwnOutput: kind === "step_completed" && readText(data, ["output", "result"]) !== "",
    toolArguments: isToolEvent
      ? readDisplayText(data, ["arguments", "args", "input", "parameters"])
      : "",
    toolResult: isToolEvent ? readDisplayText(data, ["result", "output", "response"]) : "",
    toolCalls: readToolCalls(data),
    usage: readUsage(data),
    durationMs: readEventDuration(data),
    model: readModel(data),
  };
}

/** The event in a stream message, or null when the message isn't one (other producers share the queue). */
export function parseActivityEvent(message: string): ActivityEvent | null {
  try {
    return readActivityEvent(JSON.parse(message));
  } catch {
    return null;
  }
}

/** Run ids are GUIDs; their case can differ between the API and the stream. */
export function isSameRun(left: string, right: string): boolean {
  return left.toLowerCase() === right.toLowerCase();
}

/** Adds an event in sequence order; a repeat of one already held is ignored. */
export function addActivityEvent(
  events: readonly ActivityEvent[],
  event: ActivityEvent,
): ActivityEvent[] {
  if (events.some((existing) => existing.id === event.id)) return [...events];
  const next = [...events, event];
  return next.sort((left, right) => (left.sequence ?? Infinity) - (right.sequence ?? Infinity));
}

export type ActivityStatus = "running" | "completed" | "failed";

export interface ToolCallActivity {
  key: string;
  toolName: string;
  status: ActivityStatus;
  detail: string;
  arguments: string;
  result: string;
  durationMs: number | null;
}

export interface AgentActivity {
  key: string;
  agentId: string;
  agentName: string;
  stepId: string;
  status: ActivityStatus;
  /** Skills the events say the agent used (the agent's configured skills are looked up separately). */
  skillsUsed: string[];
  toolCalls: ToolCallActivity[];
  /** Where the agent's work began and ended in the run's event order (null when unknown). */
  startSequence: number | null;
  endSequence: number | null;
  /** What the agent was given, from its first step event that says. */
  input: string;
  /** `input` was reported as exact, so it isn't inferred from the agent before. */
  hasExactInput?: boolean;
  output: string;
  detail: string;
  /** Tokens the agent used: what its completion reports, else the sum of what its events report. */
  usage: TokenUsage | null;
  /** Time taken: as reported, else from its first event to its completion. */
  durationMs: number | null;
  model: string;
}

export type RunActivityStatus =
  | "running"
  | "completed"
  | "failed"
  | "cancelled"
  | "interrupted"
  | "awaiting_approval"
  | "awaiting_input";

export interface RunActivitySummary {
  status: RunActivityStatus;
  agents: AgentActivity[];
  /** Tokens the whole run used: as reported, else the agents' total. */
  usage: TokenUsage | null;
  /** Time the run took: as reported, else from its first event to its end (null while running). */
  durationMs: number | null;
}

function timeOf(occurredAt: string): number | null {
  const time = occurredAt ? Date.parse(occurredAt) : NaN;
  return Number.isNaN(time) ? null : time;
}

function elapsedBetween(start: number | null, end: number | null): number | null {
  return start !== null && end !== null && end >= start ? end - start : null;
}

/** True for a key made up for a tool event without an id ("rag_search-1"). */
function isGeneratedToolKey(key: string, toolName: string): boolean {
  return key.startsWith(`${toolName}-`) && /^\d+$/.test(key.slice(toolName.length + 1));
}

function agentKey(event: ActivityEvent): string {
  return event.agentId || event.stepId || event.agentName;
}

const RUN_STATUS_BY_KIND: Partial<Record<ActivityKind, RunActivityStatus>> = {
  run_started: "running",
  run_completed: "completed",
  run_failed: "failed",
  run_cancelled: "cancelled",
  run_interrupted: "interrupted",
  awaiting_approval: "awaiting_approval",
  // The person decided; the backend carries on with the agent.
  approval_decided: "running",
  awaiting_input: "awaiting_input",
  input_provided: "running",
};

/**
 * The entry an agent's request (or a person's reply to it) belongs to: the agent's latest entry,
 * which is the one at work (a workflow may use an agent at several steps); with no agent named,
 * the entry at work.
 */
export function findAgentEntry(
  agents: readonly AgentActivity[],
  agentId: string,
): AgentActivity | undefined {
  const latestFirst = [...agents].reverse();
  return agentId
    ? latestFirst.find((agent) => agent.agentId === agentId)
    : latestFirst.find((agent) => agent.status === "running");
}

/** Who is doing what: each agent (step) with its status, tool calls and output, in the order they began. */
export function summarizeActivity(events: readonly ActivityEvent[]): RunActivitySummary {
  const agents: AgentActivity[] = [];
  let status: RunActivityStatus = "running";
  let runUsage: TokenUsage | null = null;
  let runDuration: number | null = null;
  let runEndedAt: number | null = null;
  const firstEventAt = events
    .map((event) => timeOf(event.occurredAt))
    .find((time) => time !== null);
  // Per agent: when it began and what its other events reported, until its completion says.
  const startedAt = new Map<AgentActivity, number | null>();
  const reportedUsage = new Map<AgentActivity, TokenUsage | null>();
  const usageSum = new Map<AgentActivity, TokenUsage | null>();

  // What each entry was first named by (agent, else step, else name), to match later events to it.
  const identities = new Map<AgentActivity, string>();

  const findAgent = (event: ActivityEvent): AgentActivity | undefined => {
    const key = agentKey(event);
    // Latest first: an agent a workflow uses at several steps has an entry per step.
    const latestFirst = [...agents].reverse();
    // A tool or skill event that names no agent belongs to the one working right now.
    if (!key) return latestFirst.find((agent) => agent.status === "running");
    // The same step may be named by its agent in one event and only by its step id in another.
    if (event.stepId) {
      const sameStep = latestFirst.find(
        (agent) =>
          agent.stepId === event.stepId &&
          (!event.agentId || !agent.agentId || agent.agentId === event.agentId),
      );
      if (sameStep) return sameStep;
    }
    const sameAgent = latestFirst.find((agent) => identities.get(agent) === key);
    if (!sameAgent) return undefined;
    // The agent again at another step of the workflow is a new entry, in the order it ran.
    const isAnotherStep =
      event.stepId !== "" && sameAgent.stepId !== "" && sameAgent.stepId !== event.stepId;
    const startsAgain =
      event.stepId === "" && event.kind === "step_started" && sameAgent.status !== "running";
    return isAnotherStep || startsAgain ? undefined : sameAgent;
  };

  const ensureAgent = (event: ActivityEvent): AgentActivity | undefined => {
    const existing = findAgent(event);
    if (existing) {
      if (!existing.agentName && event.agentName) existing.agentName = event.agentName;
      if (!existing.agentId && event.agentId) existing.agentId = event.agentId;
      if (!existing.stepId && event.stepId) existing.stepId = event.stepId;
      return existing;
    }
    const identity = agentKey(event);
    if (!identity) return undefined;
    // Unique per entry (React keys): a repeat of the same agent is numbered.
    const repeats = agents.filter((agent) => identities.get(agent) === identity).length;
    const agent: AgentActivity = {
      key: repeats > 0 ? `${identity}#${repeats + 1}` : identity,
      agentId: event.agentId,
      agentName: event.agentName,
      stepId: event.stepId,
      status: "running",
      skillsUsed: [],
      toolCalls: [],
      startSequence: event.sequence,
      endSequence: null,
      input: "",
      output: "",
      detail: "",
      usage: null,
      durationMs: null,
      model: "",
    };
    agents.push(agent);
    identities.set(agent, identity);
    startedAt.set(agent, timeOf(event.occurredAt));
    return agent;
  };

  const mergeListedToolCalls = (event: ActivityEvent) => {
    if (event.toolCalls.length === 0) return;
    const agent = ensureAgent(event);
    if (!agent) return;
    for (const call of event.toolCalls) {
      // The same call may already be known from its own tool events: by id, or else (when those
      // events carried no id) as the first call of that tool that hasn't been matched to a list yet.
      const existing =
        agent.toolCalls.find((candidate) => candidate.key === call.id) ??
        agent.toolCalls.find(
          (candidate) =>
            candidate.toolName === call.name && isGeneratedToolKey(candidate.key, call.name),
        );
      const record: ToolCallActivity = {
        key: call.id,
        toolName: call.name,
        status: call.status,
        detail: call.error,
        arguments: call.arguments,
        result: call.result,
        durationMs: call.durationMs,
      };
      if (existing) Object.assign(existing, record);
      else agent.toolCalls.push(record);
    }
  };

  /** Usage, time and model the event reports, on the agent it belongs to. */
  const recordMetrics = (event: ActivityEvent) => {
    if (!event.usage && event.durationMs === null && !event.model) return;
    const agent = ensureAgent(event);
    if (!agent) return;
    if (event.model) agent.model = event.model;
    const isEnd = event.kind === "step_completed" || event.kind === "step_failed";
    if (isEnd) {
      if (event.usage) reportedUsage.set(agent, event.usage);
      if (event.durationMs !== null) agent.durationMs = event.durationMs;
    } else if (event.usage && !event.kind.startsWith("tool_")) {
      usageSum.set(agent, addTokenUsage(usageSum.get(agent) ?? null, event.usage));
    }
  };

  // The workflow's variables as the events so far left them; a step's output is what it changed.
  let knownState: Record<string, string> = {};

  for (const event of events) {
    const stateBefore = knownState;
    if (event.state) knownState = { ...knownState, ...event.state };
    mergeListedToolCalls(event);
    const runStatus = RUN_STATUS_BY_KIND[event.kind];
    if (runStatus) {
      status = runStatus;
      if (event.usage) runUsage = event.usage;
      if (status !== "running" && status !== "awaiting_approval" && status !== "awaiting_input") {
        runEndedAt = timeOf(event.occurredAt);
        if (event.durationMs !== null) runDuration = event.durationMs;
      }
      continue;
    }
    recordMetrics(event);
    switch (event.kind) {
      case "step_started": {
        const agent = ensureAgent(event);
        if (!agent) break;
        if (agent.status === "failed") agent.detail = "";
        agent.status = "running";
        if (event.input && event.hasExactInput) {
          agent.input = event.input;
          agent.hasExactInput = true;
        } else if (event.input && !agent.input) agent.input = event.input;
        break;
      }
      case "step_completed":
      case "step_failed": {
        const agent = ensureAgent(event);
        if (!agent) break;
        agent.status = event.kind === "step_completed" ? "completed" : "failed";
        const written =
          event.state && !event.hasOwnOutput ? changedStateValues(stateBefore, event.state) : {};
        if (Object.keys(written).length > 0) agent.output = formatStateValues(written);
        else if (event.output) agent.output = event.output;
        if (event.input && !agent.input) agent.input = event.input;
        agent.endSequence = event.sequence;
        // A step that failed and then completed after a resume no longer shows the old error.
        agent.detail = event.kind === "step_failed" ? event.detail : "";
        if (event.durationMs === null) {
          agent.durationMs = elapsedBetween(startedAt.get(agent) ?? null, timeOf(event.occurredAt));
        }
        break;
      }
      case "tool_started":
      case "tool_completed":
      case "tool_failed": {
        const agent = ensureAgent(event);
        if (!agent) break;
        const toolName = event.toolName || "Tool";
        const open = [...agent.toolCalls]
          .reverse()
          .find(
            (call) =>
              call.status === "running" &&
              (event.toolCallId ? call.key === event.toolCallId : call.toolName === toolName),
          );
        const status: ActivityStatus =
          event.kind === "tool_started"
            ? "running"
            : event.kind === "tool_completed"
              ? "completed"
              : "failed";
        // A call that starts again under the same id (repeated after an interrupted attempt) is
        // the same call, not another one.
        const repeated =
          event.kind === "tool_started" && event.toolCallId
            ? agent.toolCalls.find((call) => call.key === event.toolCallId)
            : undefined;
        if (repeated) {
          Object.assign(repeated, { status, detail: "", result: "" });
        } else if (open && event.kind !== "tool_started") {
          open.status = status;
          open.detail = event.kind === "tool_failed" ? event.detail : "";
          if (event.toolArguments) open.arguments = event.toolArguments;
          if (event.toolResult) open.result = event.toolResult;
        } else {
          agent.toolCalls.push({
            key: event.toolCallId || `${toolName}-${agent.toolCalls.length + 1}`,
            toolName,
            status,
            detail: event.kind === "tool_failed" ? event.detail : "",
            arguments: event.toolArguments,
            result: event.toolResult,
            durationMs: null,
          });
        }
        break;
      }
      case "skill_used": {
        const agent = ensureAgent(event);
        if (agent && event.skillName && !agent.skillsUsed.includes(event.skillName)) {
          agent.skillsUsed.push(event.skillName);
        }
        break;
      }
      default:
        break;
    }
  }

  // Once the run is over nothing is still running, whatever the last event said. A run waiting
  // for a person's approval or answer is not over: the agent that asked is still at work.
  if (status !== "running" && status !== "awaiting_approval" && status !== "awaiting_input") {
    for (const agent of agents) {
      if (agent.status === "running")
        agent.status = status === "completed" ? "completed" : "failed";
      for (const call of agent.toolCalls) {
        if (call.status === "running") call.status = agent.status;
      }
    }
  }

  let agentsUsage: TokenUsage | null = null;
  for (const agent of agents) {
    agent.usage = reportedUsage.get(agent) ?? usageSum.get(agent) ?? null;
    agentsUsage = addTokenUsage(agentsUsage, agent.usage);
  }
  return {
    status,
    agents,
    usage: runUsage ?? agentsUsage,
    durationMs: runDuration ?? elapsedBetween(firstEventAt ?? null, runEndedAt),
  };
}

/**
 * What each agent was given, in the summary's order. An input the backend reports as exact is
 * shown as it is. Otherwise it is inferred: the first agent gets the person's request; an agent
 * that started after the one before it finished (sequential) gets only that agent's output; agents
 * that ran alongside the one before them (parallel) get what it was given. Falls back to the input
 * the events report when neither is known.
 */
export function resolveAgentInputs(agents: readonly AgentActivity[], request: string): string[] {
  const inputs: string[] = [];
  agents.forEach((agent, index) => {
    const previous = index > 0 ? agents[index - 1] : null;
    if (agent.hasExactInput) {
      inputs.push(agent.input);
      return;
    }
    if (!previous) {
      inputs.push(request.trim() || agent.input);
      return;
    }
    const ranAfterPrevious =
      previous.endSequence !== null &&
      agent.startSequence !== null &&
      agent.startSequence > previous.endSequence;
    if (ranAfterPrevious) inputs.push(previous.output || agent.input);
    else inputs.push(inputs[index - 1] || agent.input);
  });
  return inputs;
}

/** "StepCompleted" → "Step completed". */
function humanizeEventType(eventType: string): string {
  const words = eventType
    .replace(/[_.-]+/g, " ")
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .trim()
    .toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** One line for the event timeline, e.g. "Problem Analyst completed". */
export function describeActivityEvent(event: ActivityEvent): string {
  const agent = event.agentName || event.agentId || event.stepId;
  const tool = event.toolName || "a tool";
  const withDetail = (text: string) => (event.detail ? `${text}: ${event.detail}` : text);
  switch (event.kind) {
    case "run_started":
      return "Workflow started";
    case "run_completed":
      return "Workflow completed";
    case "run_failed":
      return withDetail("Workflow failed");
    case "run_cancelled":
      return "Workflow cancelled";
    case "run_interrupted":
      return "Workflow interrupted";
    case "awaiting_approval":
      return event.toolName
        ? `Waiting for approval to call ${event.toolName}`
        : "Waiting for approval";
    case "awaiting_input":
      return agent ? `${agent} asked for your input` : "Waiting for your input";
    case "input_provided":
      return "Input provided";
    case "approval_decided":
      if (/auto/i.test(event.eventType)) {
        return event.toolName
          ? `${event.toolName} approved automatically for this run`
          : "Approved automatically for this run";
      }
      return withDetail(
        event.toolName ? `Approval decided for ${event.toolName}` : "Approval decided",
      );
    case "step_started":
      return agent ? `${agent} started` : "Step started";
    case "step_completed":
      return agent ? `${agent} completed` : "Step completed";
    case "step_failed":
      return withDetail(agent ? `${agent} failed` : "Step failed");
    case "tool_started":
      return agent ? `${agent} called ${tool}` : `Called ${tool}`;
    case "tool_completed":
      return `${tool} returned`;
    case "tool_failed":
      return withDetail(`${tool} failed`);
    case "skill_used":
      return `${agent || "Agent"} used skill ${event.skillName || ""}`.trim();
    default:
      // e.g. "Agent handoff: Triage handed off to Billing", "Plan updated: plan created"
      return withDetail(
        agent
          ? `${humanizeEventType(event.eventType)} (${agent})`
          : humanizeEventType(event.eventType),
      );
  }
}
