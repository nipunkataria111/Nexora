/**
 * A run's journal from the backend's events (`GET …/runs/{runId}/events`).
 *
 * An event is short: `{ seq, type, occurredAt, stepKey, agentId, data }`. What a screen shows
 * about it is read from where the backend keeps it: an approval's or question's details from
 * `…/human-requests`, a step's agent from the published workflow version the run executes, and the
 * run's output from `run.completed`.
 */
import { apiRequest } from "../../../api/apiClient";
import { fetchAllItems } from "../../../api/pagination";
import { AppError } from "../../../errors";
import { asArray, asNumber, asString, isObject } from "../../../utils/guards";
import type { JournalEntry } from "../types";

type Json = Record<string, unknown>;

/** The most events one request may ask for. */
const MAX_EVENTS_PER_REQUEST = 500;

const EVENT_NAMES: Readonly<Record<string, string>> = {
  "run.created": "RunCreated",
  "run.started": "RunStarted",
  "run.resumed": "RunResumed",
  "run.resume_requested": "RunResumeRequested",
  // Not "RunCancel…": asking to cancel isn't yet a cancelled run.
  "run.cancel_requested": "CancellationRequested",
  "run.cancelled": "RunCancelled",
  "run.failed": "RunFailed",
  "run.completed": "RunCompleted",
  "run.awaiting_approval": "WaitingForPerson",
  "step.started": "StepStarted",
  "step.completed": "StepCompleted",
  "step.failed": "StepFailed",
  "tool.started": "ToolCalled",
  "tool.completed": "ToolCompleted",
  "tool.failed": "ToolFailed",
  "approval.requested": "ApprovalRequested",
  "approval.auto_approved": "ApprovalAutoApproved",
  "approval.approved": "ApprovalDecided",
  "approval.rejected": "ApprovalDecided",
  "approval.expired": "ApprovalDecided",
  "input.requested": "HumanInputRequested",
  "input.provided": "HumanInputProvided",
  "input.expired": "HumanInputProvided",
  "input.invalid_question": "InvalidQuestionRefused",
  // Orchestration workflows (Group Chat, Handoff, Magentic…): each agent's turn is reported like a
  // step of that agent, and handoffs and plan updates are their own events.
  "agent.turn.started": "AgentTurnStarted",
  "agent.turn.completed": "AgentTurnCompleted",
  "orchestration.handoff": "AgentHandoff",
  "orchestration.plan": "PlanUpdated",
};

function toText(value: unknown): string {
  if (value === null || value === undefined) return "";
  return typeof value === "string" ? value : JSON.stringify(value);
}

function toDataMap(data: unknown): Record<string, string> {
  const map: Record<string, string> = {};
  if (isObject(data)) {
    Object.entries(data).forEach(([key, value]) => {
      const text = toText(value);
      if (text) map[key] = text;
    });
  }
  return map;
}

function items(payload: unknown): Json[] {
  return (isObject(payload) ? asArray(payload.items) : []).filter(isObject);
}

function runPath(projectId: string, runId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(runId)}`;
}

/** The run's approvals and questions (`GET …/human-requests`). */
export async function fetchHumanRequests(
  projectId: string,
  runId: string,
  signal?: AbortSignal,
): Promise<Json[]> {
  return items(await apiRequest(`${runPath(projectId, runId)}/human-requests`, { signal }));
}

// ---------- The steps of the workflow version a run executes ----------

export interface RunSteps {
  agentsByStep: Map<string, { agentId: string; agentName: string }>;
  /** Orchestration steps: their events name the agent that acted (a participant or role agent). */
  teamSteps: Set<string>;
  /** Agent names by id (to describe handoffs). */
  agentNames: Map<string, string>;
  terminalSteps: Set<string>;
  /** The last step before the end: the run's output is shown as its reply. */
  lastWorkingStep: string;
}

const NO_STEPS: RunSteps = {
  agentsByStep: new Map(),
  teamSteps: new Set(),
  agentNames: new Map(),
  terminalSteps: new Set(),
  lastWorkingStep: "",
};

const runStepsByRun = new Map<string, Promise<RunSteps>>();

async function readRunSteps(projectId: string, runId: string): Promise<RunSteps> {
  const run = await apiRequest(runPath(projectId, runId));
  if (!isObject(run) || !asString(run.workflowId)) return NO_STEPS;
  const projectPath = `/projects/${encodeURIComponent(projectId)}`;
  const [version, agents] = await Promise.all([
    apiRequest(
      `${projectPath}/workflows/${encodeURIComponent(asString(run.workflowId))}/versions/${asNumber(run.workflowVersion, 1)}`,
    ),
    fetchAllItems(`${projectPath}/agents`).catch((): unknown[] => []),
  ]);
  const names = new Map(
    agents.filter(isObject).map((agent) => [asString(agent.id), asString(agent.name)]),
  );
  const definition = isObject(version) && isObject(version.definition) ? version.definition : {};
  const agentsByStep = new Map<string, { agentId: string; agentName: string }>();
  const terminalSteps = new Set<string>();
  const teamSteps = new Set<string>();
  let lastWorkingStep = "";
  asArray(definition.steps)
    .filter(isObject)
    .forEach((step) => {
      const key = asString(step.key);
      if (step.type === "terminal") {
        terminalSteps.add(key);
        return;
      }
      lastWorkingStep = key;
      if (Array.isArray(step.participants)) {
        // An agent team: the step is the team's, and each of its events names the agent that acted.
        teamSteps.add(key);
        agentsByStep.set(key, { agentId: "", agentName: "" });
        return;
      }
      const parallelIds = asArray(step.parallelAgentIds).map((agentId) => asString(agentId));
      const agentIds = parallelIds.length > 1 ? parallelIds : [asString(step.agentId)];
      const agentName = agentIds
        .map((agentId) => names.get(agentId))
        .filter(Boolean)
        .join(", ");
      // Parallel agents share one step, so it isn't attributed to either alone.
      agentsByStep.set(key, { agentId: parallelIds.length > 1 ? "" : agentIds[0], agentName });
    });
  return { agentsByStep, teamSteps, agentNames: names, terminalSteps, lastWorkingStep };
}

/** A run executes one immutable version, so its steps are read once; a failure is retried. */
function loadRunSteps(projectId: string, runId: string): Promise<RunSteps> {
  const key = `${projectId}:${runId}`;
  let steps = runStepsByRun.get(key);
  if (!steps) {
    steps = readRunSteps(projectId, runId);
    runStepsByRun.set(key, steps);
    steps.catch(() => runStepsByRun.delete(key));
  }
  // Without them the journal still reads; steps just show by their keys.
  return steps.catch(() => NO_STEPS);
}

// ---------- Events → journal entries ----------

/**
 * The request an `…requested` event announces: the one it names, when it names one (the questions
 * of one call share their time). Otherwise the backend writes both in one transaction, so their
 * times are identical; the step, agent and tool confirm it.
 */
export function findRequest(
  event: Json,
  requests: readonly Json[],
  kind: string,
): Json | undefined {
  const tool = isObject(event.data) ? asString(event.data.tool) : "";
  const requestId = isObject(event.data) ? asString(event.data.requestId) : "";
  const named = requests.find((request) => requestId !== "" && request.id === requestId);
  if (named) return named;
  const candidates = requests.filter(
    (request) =>
      request.kind === kind &&
      (!event.stepKey || request.stepKey === event.stepKey) &&
      (!event.agentId || request.agentId === event.agentId) &&
      (!tool || request.tool === tool),
  );
  return (
    candidates.find((request) => request.requestedAt === event.occurredAt) ?? candidates.at(-1)
  );
}

function describeRequest(request: Json | undefined, kind: "approval" | "input") {
  if (!request) return {};
  const requestId = asString(request.id);
  if (kind === "approval") {
    return toDataMap({
      approvalId: requestId,
      agentId: request.agentId,
      toolName: request.tool,
      arguments: request.arguments,
      // the viewer may reject it, but only the run's starter may approve it
      starterOnly: request.starterOnly === true ? true : undefined,
    });
  }
  const options = asArray(request.options);
  return toDataMap({
    inputId: requestId,
    agentId: request.agentId,
    question: request.question,
    context: request.context,
    ...(options.length > 0
      ? {
          options,
          allowMultiple: request.allowMultiple === true,
          maxSelections: request.maxSelections,
          allowText: request.allowText !== false,
        }
      : {}),
  });
}

export function toJournalEntries(
  events: readonly Json[],
  requests: readonly Json[],
  steps: RunSteps,
): JournalEntry[] {
  const completed = events.find((event) => event.type === "run.completed");
  const output = isObject(completed?.data) ? completed.data.output : undefined;
  return events.map((event) => {
    const backendType = asString(event.type);
    if (typeof event.seq !== "number" || !backendType) {
      throw new AppError("UNKNOWN_ERROR", "Received an invalid run event from the server.");
    }
    const stepKey = asString(event.stepKey);
    let type = EVENT_NAMES[backendType] ?? backendType;
    let data: Record<string, string> = {
      ...toDataMap(event.data),
      ...toDataMap({ stepId: stepKey, agentId: event.agentId }),
    };
    const requestId = isObject(event.data) ? asString(event.data.requestId) : "";
    const decided = requests.find((request) => request.id === requestId);

    if (steps.terminalSteps.has(stepKey) && backendType.startsWith("step.")) {
      // The closing step does no agent's work. When the run's output is known, it is reported as
      // what the last working step wrote, which is how the screens show a run's result.
      const stateText =
        backendType === "step.completed" && isObject(output) ? JSON.stringify(output) : "";
      if (stateText && steps.lastWorkingStep) {
        const agent = steps.agentsByStep.get(steps.lastWorkingStep);
        data = toDataMap({ stepId: steps.lastWorkingStep, ...agent, state: stateText });
      } else {
        type = "ResultCollected";
        data = {};
      }
    } else if (steps.teamSteps.has(stepKey) && backendType.startsWith("step.")) {
      // The team's own start and end: not any one agent's work. Its end still carries the tokens every
      // model call of the team used (the manager's and all participants'), which no single turn reports.
      type =
        backendType === "step.completed"
          ? "TeamFinished"
          : backendType === "step.failed"
            ? "TeamFailed"
            : "TeamStarted";
      const finished = isObject(event.data) ? event.data : {};
      data = toDataMap({ stepId: stepKey, code: finished.code, tokenUsage: finished.tokenUsage });
    } else if (backendType.startsWith("step.")) {
      data = { ...data, ...toDataMap(steps.agentsByStep.get(stepKey)) };
    } else if (backendType.startsWith("agent.turn.")) {
      const agentId = asString(event.agentId);
      data = { ...data, ...toDataMap({ agentName: steps.agentNames.get(agentId) }) };
    } else if (backendType === "orchestration.handoff" && isObject(event.data)) {
      const nameOf = (id: unknown) => steps.agentNames.get(asString(id)) || asString(id);
      data = {
        ...data,
        message: `${nameOf(event.data.fromAgentId)} handed off to ${nameOf(event.data.toAgentId)}`,
      };
    } else if (backendType === "orchestration.plan" && isObject(event.data)) {
      data = { ...data, message: asString(event.data.kind).replace(/_/g, " ") };
    } else if (steps.teamSteps.has(stepKey) && backendType.startsWith("tool.")) {
      // In a team, the agent that called the tool is named by the event itself.
      data = {
        ...data,
        ...toDataMap({ agentName: steps.agentNames.get(asString(event.agentId)) }),
      };
    } else if (backendType.startsWith("tool.")) {
      // A call is listed where its step is. Parallel agents share one step, so naming the one that
      // called would list that agent apart from its step.
      const agent = steps.agentsByStep.get(stepKey);
      if (agent) {
        data = { ...data, ...toDataMap(agent) };
        if (!agent.agentId) delete data.agentId;
      }
    } else if (backendType === "approval.requested" || backendType === "approval.auto_approved") {
      data = {
        ...data,
        ...describeRequest(findRequest(event, requests, "approval"), "approval"),
      };
    } else if (backendType === "input.requested") {
      data = { ...data, ...describeRequest(findRequest(event, requests, "input"), "input") };
    } else if (backendType.startsWith("approval.")) {
      data = toDataMap({
        approvalId: requestId,
        toolName: decided?.tool,
        status: backendType === "approval.approved" ? "Approved" : "Rejected",
      });
    } else if (backendType === "input.provided" || backendType === "input.expired") {
      data = toDataMap({
        inputId: requestId,
        selectedOptions: decided?.selectedOptions,
        response: decided?.response,
      });
    }
    const timestamp = asString(event.occurredAt);
    return { sequence: event.seq, type, data, ...(timestamp ? { timestamp } : {}) };
  });
}

/** The journal is append-only and ordered by sequence; `afterSequence` pages through it. */
export async function fetchRunJournal(
  projectId: string,
  runId: string,
  afterSequence: number,
  limit: number,
  signal?: AbortSignal,
): Promise<JournalEntry[]> {
  const query = `?afterSeq=${afterSequence}&limit=${Math.min(limit, MAX_EVENTS_PER_REQUEST)}`;
  const payload = await apiRequest(`${runPath(projectId, runId)}/events${query}`, { signal });
  if (!isObject(payload) || !Array.isArray(payload.items)) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid run journal from the server.");
  }
  const events = items(payload);
  if (events.length === 0) return [];
  const needsRequests = events.some((event) => /^(approval|input)\./.test(asString(event.type)));
  const needsSteps = events.some((event) =>
    /^(step|tool|agent|orchestration)\./.test(asString(event.type)),
  );
  const [requests, steps] = await Promise.all([
    needsRequests ? fetchHumanRequests(projectId, runId, signal) : Promise.resolve([]),
    needsSteps ? loadRunSteps(projectId, runId) : Promise.resolve(NO_STEPS),
  ]);
  return toJournalEntries(events, requests, steps);
}
