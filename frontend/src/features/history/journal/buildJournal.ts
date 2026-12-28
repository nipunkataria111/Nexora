import { isObject } from "../../../utils/guards";
import {
  CONSUMED_STEP_FIELDS,
  readAgentTexts,
  readExecutionSeconds,
  readReferences,
} from "./readStepFields";
import { findRunRequest } from "./readRunRequest";
import type {
  JournalArtifact,
  JournalEvent,
  JournalFailure,
  JournalStep,
  JournalStepError,
  JournalTokenUsage,
  JournalVariable,
  JournalToolCall,
  RunJournalModel,
  RunOutputItem,
} from "../types";

/**
 * Turns a run's flat journal into steps. Everything comes from the journal itself: a step is the
 * events that share a `stepId`; its output is the workflow variables its `StepCompleted.state`
 * added or changed; its input is the variables available when it started. See docs/history-page.md.
 */

interface BuildOptions {
  /** True while the run can still add events, so an unfinished step is "running", not "incomplete". */
  isRunActive: boolean;
}

type VariableMap = Record<string, string>;

interface DraftStep extends Omit<JournalStep, "status" | "durationSeconds"> {
  isFinished: boolean;
  isSkipped: boolean;
}

const STEP_EVENT_PATTERN = /^Step(Started|Completed|Failed|Skipped)$/;
const TOOL_NAME_FIELDS = ["toolName", "name", "functionName", "tool"];

/** The tool's name when the event carries one ("" otherwise; the id alone is not a name). */
function readToolName(data: Record<string, string>): string {
  const field = TOOL_NAME_FIELDS.find((key) => data[key] && data[key] !== data.toolId);
  return field ? data[field] : "";
}

/** Ids compared without case or punctuation: `step-a1` and `step_a1` are the same step. */
function toComparableKey(value: string): string {
  return value.replace(/[^A-Za-z0-9]/g, "_").toLowerCase();
}

/**
 * The on-screen name of a workflow variable. The builder names a step's output `<stepId>_result`
 * (and `<stepId>.<agentId>` for parallel agents); those internal ids mean nothing to a reader, so
 * they are named after the step instead.
 */
function labelVariable(key: string, steps: readonly { stepId: string; name: string }[]): string {
  const comparableKey = toComparableKey(key);
  const producer = steps.find((step) => {
    const stepKey = toComparableKey(step.stepId);
    return (
      Boolean(stepKey) &&
      (comparableKey === `${stepKey}_result` || key.startsWith(`${step.stepId}.`))
    );
  });
  if (!producer) return key;
  return producer.name && producer.name !== producer.stepId
    ? `Result of ${producer.name}`
    : "Step result";
}
const TOOL_EVENT_PATTERN = /^Tool(Called|Completed|Failed)$/;

function parseStringArray(value: string | undefined): string[] {
  if (!value) return [];
  try {
    const parsed: unknown = JSON.parse(value);
    return Array.isArray(parsed)
      ? parsed.filter((item): item is string => typeof item === "string")
      : [];
  } catch {
    return [];
  }
}

function readAgentNames(data: Record<string, string>): string[] {
  const names = parseStringArray(data.agentNames);
  if (names.length > 0) return names;
  const ids = parseStringArray(data.agentIds);
  if (ids.length > 0) return ids;
  return data.agentName || data.agentId ? [data.agentName || data.agentId] : [];
}

/** The workflow variables in a `StepCompleted.state`; null when it is missing or not an object. */
function parseState(rawState: string | undefined): VariableMap | null {
  if (!rawState) return null;
  try {
    const parsed: unknown = JSON.parse(rawState);
    if (!isObject(parsed)) return null;
    return Object.fromEntries(
      Object.entries(parsed).map(([key, value]) => [
        key,
        typeof value === "string" ? value : (JSON.stringify(value) ?? ""),
      ]),
    );
  } catch {
    return null;
  }
}

function readCount(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : 0;
}

/**
 * `{"inputTokens":n,"outputTokens":n,"totalTokens":n}` as a JSON string. Null when absent or
 * unreadable, so "not reported" is never shown as zero tokens.
 */
export function parseTokenUsage(rawUsage: string | undefined): JournalTokenUsage | null {
  if (!rawUsage) return null;
  try {
    const parsed: unknown = JSON.parse(rawUsage);
    if (!isObject(parsed)) return null;
    const inputTokens = readCount(parsed.inputTokens);
    const outputTokens = readCount(parsed.outputTokens);
    const totalTokens = readCount(parsed.totalTokens) || inputTokens + outputTokens;
    return { inputTokens, outputTokens, totalTokens };
  } catch {
    return null;
  }
}

/**
 * The run's tokens: its steps' plus those an agent team (Group Chat, Handoff, Magentic) reported when
 * it ended. A team is one step on the backend, so its usage is not on any agent turn or graph step.
 */
function sumTokenUsage(
  steps: readonly JournalStep[],
  teams: readonly JournalTokenUsage[],
): JournalTokenUsage | null {
  const reported = [
    ...steps.flatMap((step) => (step.tokenUsage ? [step.tokenUsage] : [])),
    ...teams,
  ];
  if (reported.length === 0) return null;
  return {
    inputTokens: reported.reduce((sum, usage) => sum + usage.inputTokens, 0),
    outputTokens: reported.reduce((sum, usage) => sum + usage.outputTokens, 0),
    totalTokens: reported.reduce((sum, usage) => sum + usage.totalTokens, 0),
  };
}

function secondsBetween(startedAt: string | null, endedAt: string | null): number | null {
  if (!startedAt || !endedAt) return null;
  const elapsedMs = Date.parse(endedAt) - Date.parse(startedAt);
  return Number.isNaN(elapsedMs) || elapsedMs < 0 ? null : elapsedMs / 1000;
}

function toDraftStep(position: number, stepId: string): DraftStep {
  return {
    key: `${stepId}#${position}`,
    position,
    stepId,
    name: stepId,
    stepType: "",
    agentNames: [],
    startedAt: null,
    endedAt: null,
    input: [],
    output: [],
    toolCalls: [],
    artifacts: [],
    error: null,
    tokenUsage: null,
    agentInput: [],
    agentOutput: [],
    tools: [],
    skills: [],
    executionSeconds: null,
    otherFields: [],
    events: [],
    isFinished: false,
    isSkipped: false,
  };
}

function resolveStatus(step: DraftStep, isRunActive: boolean, isLast: boolean) {
  if (step.error) return "failed" as const;
  if (step.isSkipped) return "skipped" as const;
  if (step.isFinished) return "completed" as const;
  return isRunActive && isLast ? ("running" as const) : ("incomplete" as const);
}

function findFailure(
  events: readonly JournalEvent[],
  steps: readonly JournalStep[],
): JournalFailure | null {
  const failedStep = steps.find((step) => step.error);
  const runFailure = events.find((event) => event.type === "RunFailed");
  // A step that failed and was then retried successfully is not a failed run.
  const isRunCompleted = events.some((event) => event.type === "RunCompleted");
  if (!runFailure && (!failedStep || isRunCompleted)) return null;
  return {
    code: failedStep?.error?.code || runFailure?.data.code || "",
    message: failedStep?.error?.message ?? "",
    stepName: failedStep?.name ?? "",
  };
}

export function buildRunJournal(
  journal: readonly JournalEvent[],
  { isRunActive }: BuildOptions,
): RunJournalModel {
  const events = [...journal].sort((first, second) => first.sequence - second.sequence);
  const steps: DraftStep[] = [];
  const runEvents: JournalEvent[] = [];
  const latestByStepId = new Map<string, DraftStep>();
  const producers = new Map<string, DraftStep>();
  let state: VariableMap = {};
  let openStep: DraftStep | null = null;
  const teamUsage: JournalTokenUsage[] = [];

  function snapshotInput(): JournalVariable[] {
    return Object.entries(state).map(([key, value]) => {
      const producer = producers.get(key);
      return {
        key,
        label: key,
        value,
        producedBy: producer ? { position: producer.position, name: producer.name } : null,
      };
    });
  }

  /** A restarted step (resume, loop) is a new occurrence; later events belong to the latest one. */
  function getStep(stepId: string, startsNew: boolean): DraftStep {
    const existing = latestByStepId.get(stepId);
    if (existing && !(startsNew && existing.events.some((event) => event.type === "StepStarted"))) {
      return existing;
    }
    const step = toDraftStep(steps.length + 1, stepId);
    step.input = snapshotInput();
    steps.push(step);
    latestByStepId.set(stepId, step);
    return step;
  }

  function applyStepEvent(event: JournalEvent, phase: string) {
    const stepId = event.data.stepId ?? "";
    const step = getStep(stepId, phase === "Started");
    step.events.push(event);
    Object.entries(event.data)
      .filter(([key]) => !CONSUMED_STEP_FIELDS.has(key))
      .forEach(([key, value]) => {
        const existing = step.otherFields.find((field) => field.key === key);
        if (existing) existing.value = value;
        else step.otherFields.push({ key, value });
      });
    const agentNames = readAgentNames(event.data);
    if (agentNames.length > 0) {
      step.agentNames = agentNames;
      step.name = agentNames.join(" + ");
    }
    if (phase === "Started") {
      step.agentInput = readAgentTexts(event.data.input);
      step.startedAt = event.timestamp;
      step.stepType = event.data.type ?? step.stepType;
      openStep = step;
      return;
    }
    step.endedAt = event.timestamp;
    if (openStep === step) openStep = null;
    if (phase === "Skipped") {
      step.isSkipped = true;
      return;
    }
    step.isFinished = true;
    step.tokenUsage = parseTokenUsage(event.data.tokenUsage) ?? step.tokenUsage;
    if (phase === "Failed") {
      const error: JournalStepError = {
        code: event.data.code ?? "",
        message: event.data.message ?? "",
      };
      step.error = error;
      return;
    }
    // Completed after a resume: the earlier failure of this step is over.
    step.error = null;
    // A field this event doesn't carry keeps what an earlier event of the step reported: the input
    // comes when the step starts, and the run's closing event repeats the last step's completion.
    const keepIfAbsent = <T>(next: T[], current: T[]) => (next.length > 0 ? next : current);
    step.agentInput = keepIfAbsent(readAgentTexts(event.data.input), step.agentInput);
    step.agentOutput = keepIfAbsent(readAgentTexts(event.data.output), step.agentOutput);
    step.tools = keepIfAbsent(readReferences(event.data.tools), step.tools);
    step.skills = keepIfAbsent(readReferences(event.data.skills), step.skills);
    step.executionSeconds =
      readExecutionSeconds(event.data.executionTimeTaken) ?? step.executionSeconds;
    const nextState = parseState(event.data.state);
    if (!nextState) return;
    step.output = Object.entries(nextState)
      .filter(([key, value]) => state[key] !== value)
      .map(([key, value]) => ({ key, label: key, value, producedBy: null }));
    step.output.forEach(({ key }) => producers.set(key, step));
    state = nextState;
  }

  function applyToolEvent(event: JournalEvent, phase: string) {
    const target = openStep;
    if (!target) {
      runEvents.push(event);
      return;
    }
    target.events.push(event);
    const toolId = event.data.toolId ?? "";
    const name = readToolName(event.data);
    if (phase === "Called") {
      target.toolCalls.push({ toolId, name, status: "running", error: "" });
      return;
    }
    const pendingCall =
      [...target.toolCalls]
        .reverse()
        .find((call) => call.toolId === toolId && call.status === "running") ?? null;
    const call: JournalToolCall = pendingCall ?? { toolId, name, status: "running", error: "" };
    if (!pendingCall) target.toolCalls.push(call);
    call.name ||= name;
    call.status = phase === "Failed" ? "failed" : "completed";
    call.error = event.data.error ?? "";
  }

  function toArtifact(event: JournalEvent): JournalArtifact {
    return {
      artifactId: event.data.artifactId ?? "",
      name: event.data.fileName || event.data.key || event.data.artifactId || "",
      contentType: event.data.contentType ?? "",
    };
  }

  function applyArtifactEvent(event: JournalEvent) {
    if (!openStep) {
      runEvents.push(event);
      return;
    }
    openStep.events.push(event);
    openStep.artifacts.push(toArtifact(event));
  }

  events.forEach((event) => {
    const stepPhase = STEP_EVENT_PATTERN.exec(event.type)?.[1];
    const toolPhase = TOOL_EVENT_PATTERN.exec(event.type)?.[1];
    if (stepPhase && event.data.stepId) applyStepEvent(event, stepPhase);
    else if (toolPhase) applyToolEvent(event, toolPhase);
    else if (event.type === "ArtifactCreated") applyArtifactEvent(event);
    else if (event.type === "TeamFinished" || event.type === "TeamFailed") {
      const usage = parseTokenUsage(event.data.tokenUsage);
      if (usage) teamUsage.push(usage);
      const owner = event.data.stepId ? latestByStepId.get(event.data.stepId) : undefined;
      if (owner) owner.events.push(event);
      else runEvents.push(event);
    } else if (event.data.stepId && latestByStepId.has(event.data.stepId)) {
      latestByStepId.get(event.data.stepId)?.events.push(event);
    } else runEvents.push(event);
  });

  // Names can arrive after a later step already read a variable (parallel agents), so the
  // "produced by" labels are resolved once the whole journal has been read.
  const label = (variable: JournalVariable): JournalVariable => ({
    ...variable,
    label: labelVariable(variable.key, steps),
  });
  const finishedSteps: JournalStep[] = steps.map((draft, index) => ({
    key: draft.key,
    position: draft.position,
    stepId: draft.stepId,
    name: draft.name,
    stepType: draft.stepType,
    agentNames: draft.agentNames,
    status: resolveStatus(draft, isRunActive, index === steps.length - 1),
    startedAt: draft.startedAt,
    endedAt: draft.endedAt,
    durationSeconds: secondsBetween(draft.startedAt, draft.endedAt),
    input: draft.input.map((variable) => ({
      ...label(variable),
      producedBy: variable.producedBy
        ? {
            position: variable.producedBy.position,
            name: steps[variable.producedBy.position - 1].name,
          }
        : null,
    })),
    output: draft.output.map(label),
    // A call's event may carry only the tool's id; the step's tool list names it.
    toolCalls: draft.toolCalls.map((call) => ({
      ...call,
      name: call.name || draft.tools.find((tool) => tool.id === call.toolId)?.name || "",
    })),
    artifacts: draft.artifacts,
    error: draft.error,
    tokenUsage: draft.tokenUsage,
    agentInput: draft.agentInput,
    agentOutput: draft.agentOutput,
    tools: draft.tools,
    skills: draft.skills,
    executionSeconds: draft.executionSeconds,
    otherFields: draft.otherFields,
    events: draft.events,
  }));

  // The run's output is what its last step with any output returned: the agent text when there
  // is one, otherwise the data the step wrote. Earlier steps' results are feeds into it, not output.
  const finalStep = [...finishedSteps]
    .reverse()
    .find((step) => !step.error && (step.agentOutput.length > 0 || step.output.length > 0));
  const outputItems: RunOutputItem[] = !finalStep
    ? []
    : finalStep.agentOutput.length > 0
      ? finalStep.agentOutput.map((text, textIndex) => ({
          label: finalStep.agentNames[textIndex] ?? `Agent ${textIndex + 1}`,
          text,
        }))
      : finalStep.output.map(({ label: variableLabel, value }) => ({
          label: variableLabel,
          text: value,
        }));

  const stampedEvents = events.filter((event) => event.timestamp);
  return {
    request: findRunRequest(runEvents, finishedSteps[0] ?? null),
    steps: finishedSteps,
    output: {
      items: outputItems,
      // Files journaled after their step closed belong to the run, so they are listed too.
      artifacts: [
        ...finishedSteps.flatMap((step) => step.artifacts),
        ...runEvents.filter((event) => event.type === "ArtifactCreated").map(toArtifact),
      ],
    },
    runEvents,
    failure: findFailure(events, finishedSteps),
    tokenUsage: sumTokenUsage(finishedSteps, teamUsage),
    startedAt: stampedEvents[0]?.timestamp ?? null,
    endedAt: stampedEvents.at(-1)?.timestamp ?? null,
    eventCount: events.length,
  };
}
