import { apiRequest } from "../../../api/apiClient";
import { notSupported } from "../../../api/backendLimits";
import { fetchAllItems } from "../../../api/pagination";
import { updateVersioned } from "../../../api/versioned";
import { AppError, toAppError } from "../../../errors";
import { asArray, asBoolean, asString, isObject } from "../../../utils/guards";
import type {
  CreateWorkflowFormValues,
  OrchestrationSettings,
  WorkflowBackendDefinition,
  WorkflowBranchDraft,
  WorkflowDetail,
  WorkflowDetailsFormValues,
  WorkflowDryRunResult,
  WorkflowPhase,
  WorkflowRoleOption,
  WorkflowRouting,
  WorkflowStatus,
  WorkflowStep,
  WorkflowStepDraft,
  WorkflowStepType,
  WorkflowSummary,
  WorkflowType,
  WorkflowValidationIssue,
  WorkflowValidationResult,
} from "../types";
import {
  carryForward,
  defaultOutputVariable,
  planSteps,
  readOutputVariable,
  toStepId,
} from "../workflowStepReads";

/**
 * Workflows live inside a project (`/projects/{projectId}/workflows`). The backend stores a graph:
 * `steps` (each with a `key`), `edges` between them and an `entryStepKey`. A definition needs a
 * `terminal` step, whose `reads` are the run's output. The builder edits a chain of steps whose
 * condition steps can branch (and loop back a limited number of times); the closing terminal step
 * (`END_STEP_KEY`) is added here and not shown. An orchestration workflow (Group Chat, Handoff…) is
 * one orchestration step and that terminal step.
 *
 * A run executes the published version, so saving an active workflow publishes it again.
 */
function workflowsPath(projectId: string, workflowId?: string, subPath = ""): string {
  const collectionPath = `/projects/${encodeURIComponent(projectId)}/workflows`;
  return workflowId
    ? `${collectionPath}/${encodeURIComponent(workflowId)}${subPath}`
    : collectionPath;
}

/** The terminal step the builder's chain ends in. */
export const END_STEP_KEY = "end";
/** A branch that leads to the end of the workflow. */
export const END_BRANCH_TARGET = END_STEP_KEY;

const MAX_TITLE_KEY_LENGTH = 48;

/** One entry of the backend's workflow-type registry. */
export function normalizeWorkflowType(payload: unknown): WorkflowType {
  const record = requireRecord(payload, "workflow type", "code");
  const participants = isObject(record.participants) ? record.participants : null;
  const loopIterations = isObject(record.loopIterations) ? record.loopIterations : null;
  return {
    id: asString(record.code),
    code: asString(record.code),
    name: asString(record.name),
    description: asString(record.description),
    family: asString(record.family) === "orchestration" ? "orchestration" : "graph",
    available: record.available !== false,
    features: asArray(record.features).map((feature) => asString(feature)),
    participants: participants
      ? {
          min: readOptionalNumber(participants.min) ?? 0,
        }
      : null,
    roles: readRecords(record.roles).map((role) => ({
      field: asString(role.field),
      name: asString(role.name),
      description: asString(role.description),
    })),
    limits: readRecords(record.limits).map((limit) => ({
      field: asString(limit.field),
      name: asString(limit.name),
      description: asString(limit.description),
      required: limit.required !== false,
      min: readOptionalNumber(limit.min) ?? 1,
      max: readOptionalNumber(limit.max),
    })),
    loopIterations: loopIterations
      ? {
          min: readOptionalNumber(loopIterations.min) ?? 1,
          max: readOptionalNumber(loopIterations.max),
        }
      : null,
  };
}

export function hasFeature(workflowType: WorkflowType | null | undefined, feature: string) {
  return Boolean(workflowType?.features.includes(feature));
}

function requireRecord(payload: unknown, resourceName: string, idField = "id") {
  if (!isObject(payload) || !asString(payload[idField])) {
    throw new AppError("UNKNOWN_ERROR", `Received an invalid ${resourceName} from the server.`);
  }
  return payload;
}

function readOptionalNumber(value: unknown): number | null {
  const parsed = typeof value === "string" && value.trim() ? Number(value) : value;
  return typeof parsed === "number" && Number.isFinite(parsed) ? parsed : null;
}

function readRecords(value: unknown): Record<string, unknown>[] {
  return asArray(value).filter(isObject);
}

/** Only "active" can run; "draft" and "paused" are inactive. */
function toWorkflowStatus(record: Record<string, unknown>): WorkflowStatus {
  return asString(record.status).toLowerCase() === "active" ? "active" : "inactive";
}

// ---------- Step keys ----------

/**
 * A step has no title on the backend, only a key (`^[a-z][a-z0-9_-]{0,63}$`), so the title is kept
 * as its key: "Analyse requirements" is stored as `analyse-requirements`.
 */
export function toStepKey(title: string): string {
  const slug = title
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^a-z0-9_]+/g, "-")
    .replace(/^[^a-z]+/, "")
    .slice(0, MAX_TITLE_KEY_LENGTH)
    .replace(/-+$/, "");
  return slug || "step";
}

/** `analyse-requirements` → "Analyse requirements". */
export function toStepTitle(key: string): string {
  const words = key.replace(/-+/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** An orchestration step names its agents in `participants` (whatever its type's code). */
function isOrchestrationStep(rawStep: Record<string, unknown>): boolean {
  return Array.isArray(rawStep.participants);
}

function readStepType(rawStep: Record<string, unknown>): WorkflowStepType {
  if (isOrchestrationStep(rawStep)) return "orchestration";
  const type = asString(rawStep.type);
  if (type === "tool") return "tool";
  if (type === "human_input") return "approval";
  if (type === "router" || type === "agentic_router") return "condition";
  if (type === "terminal") return "end";
  return "agent";
}

function readParallelAgentIds(rawStep: Record<string, unknown>): string[] {
  return asArray(rawStep.parallelAgentIds)
    .map((agentId) => asString(agentId))
    .filter(Boolean);
}

/** Steps along the chain from the entry step; steps off it (branches) follow in stored order. */
function orderSteps(
  rawSteps: Record<string, unknown>[],
  edges: Record<string, unknown>[],
  entryKey: string,
) {
  const stepsByKey = new Map(rawSteps.map((rawStep) => [asString(rawStep.key), rawStep]));
  const ordered: Record<string, unknown>[] = [];
  const visited = new Set<string>();
  let key = entryKey;
  while (key && stepsByKey.has(key) && !visited.has(key)) {
    ordered.push(stepsByKey.get(key) as Record<string, unknown>);
    visited.add(key);
    key = asString(edges.find((edge) => edge.from === key)?.to);
  }
  return [...ordered, ...rawSteps.filter((rawStep) => !visited.has(asString(rawStep.key)))];
}

/** Fields of an orchestration step that are not settings of its own (as stored). */
const ORCHESTRATION_BASE_FIELDS = new Set([
  "key",
  "type",
  "reads",
  "writes",
  "participants",
  "startAgentId",
  "handoffs",
]);

/** Every agent an orchestration step names: participants, then role agents (string settings). */
function readOrchestrationAgentIds(rawStep: Record<string, unknown>): string[] {
  const participantIds = readRecords(rawStep.participants).map((participant) =>
    asString(participant.agentId),
  );
  const roleIds = Object.entries(rawStep)
    .filter(([field, value]) => !ORCHESTRATION_BASE_FIELDS.has(field) && typeof value === "string")
    .map(([, value]) => asString(value));
  return [...new Set([...participantIds, ...roleIds].filter(Boolean))];
}

/** An orchestration step as the builder edits it: role fields hold agent ids, limits numbers. */
function readOrchestration(rawStep: Record<string, unknown>): OrchestrationSettings {
  const settings = Object.entries(rawStep).filter(
    ([field]) => !ORCHESTRATION_BASE_FIELDS.has(field),
  );
  return {
    stepKey: asString(rawStep.key),
    participants: readRecords(rawStep.participants).map((participant) => ({
      agentId: asString(participant.agentId),
      responsibility: asString(participant.responsibility),
    })),
    roles: Object.fromEntries(
      settings
        .filter(([, value]) => typeof value === "string")
        .map(([field, value]) => [field, asString(value)]),
    ),
    limits: Object.fromEntries(
      settings
        .filter(([, value]) => typeof value === "number")
        .map(([field, value]) => [field, String(value)]),
    ),
    startAgentId: asString(rawStep.startAgentId),
    handoffs: readRecords(rawStep.handoffs).map((route) => ({
      from: asString(route.from),
      to: asArray(route.to).map((target) => asString(target)),
      description: asString(route.description),
    })),
  };
}

/** A condition step's decision: an agent (`agentic_router`) or a variable's value (`router`). */
function readRouting(rawStep: Record<string, unknown>): WorkflowRouting {
  return asString(rawStep.type) === "router"
    ? { mode: "variable", variable: asString(asArray(rawStep.reads)[0]) }
    : { mode: "agent", variable: "" };
}

function readBranches(key: string, edges: Record<string, unknown>[]): WorkflowBranchDraft[] {
  return edges
    .filter((edge) => asString(edge.from) === key)
    .map((edge) => {
      const maxIterations = readOptionalNumber(edge.maxIterations);
      return {
        label: asString(edge.when),
        targetKey: asString(edge.to),
        isDefault: edge.default === true,
        maxIterations: maxIterations === null ? "" : String(maxIterations),
      };
    });
}

function toStep(
  rawStep: Record<string, unknown>,
  edges: Record<string, unknown>[] = [],
): WorkflowStep {
  const key = asString(rawStep.key);
  const type = readStepType(rawStep);
  const parallelAgentIds =
    type === "orchestration" ? readOrchestrationAgentIds(rawStep) : readParallelAgentIds(rawStep);
  const performerId = asString(rawStep.agentId) || asString(rawStep.toolId);
  return {
    id: key,
    type,
    title: asString(rawStep.question) || toStepTitle(key),
    subtitle: parallelAgentIds.length > 1 ? "" : performerId,
    parallelAgentIds:
      parallelAgentIds.length > 1 || type === "orchestration" ? parallelAgentIds : [],
    outputVariable: readOutputVariable(asArray(rawStep.writes)),
    runState: "pending",
    ...(type === "condition"
      ? { routing: readRouting(rawStep), branches: readBranches(key, edges) }
      : {}),
  };
}

/** Agent names carried on the stored steps; this backend sends none, so the views look them up. */
export function readStepAgentNames(
  stepsById: WorkflowBackendDefinition["stepsById"],
): Map<string, string> {
  const names = new Map<string, string>();
  for (const rawStep of Object.values(stepsById)) {
    const agentId = asString(rawStep.agentId);
    const agentName = asString(rawStep.agentName).trim();
    if (agentId && agentName) names.set(agentId, agentName);
  }
  return names;
}

// ---------- Reading ----------

/** A listed workflow (`{ id, name, description, status, draftRevision, … }`) → summary. */
export function normalizeWorkflowSummary(payload: unknown): WorkflowSummary {
  const record = requireRecord(payload, "workflow");
  const version = readOptionalNumber(record.publishedVersion);
  return {
    id: asString(record.id),
    name: asString(record.name),
    description: asString(record.description),
    status: toWorkflowStatus(record),
    version: version === null ? "" : `v${version}`,
    runCount: null,
    approvedScope: "",
    lastRunAt: null,
    assignedRoles: readRecords(record.assignedRoles).map(toRoleOption),
    phase: toWorkflowPhase(record.phase),
  };
}

function toWorkflowPhase(value: unknown): WorkflowPhase | null {
  if (!isObject(value) || !asString(value.id)) return null;
  return {
    id: asString(value.id),
    name: asString(value.name),
    roleRestricted: value.roleRestricted === true,
    roles: readRecords(value.roles).map(toRoleOption),
  };
}

function toRoleOption(record: Record<string, unknown>): WorkflowRoleOption {
  return {
    id: asString(record.id),
    name: asString(record.name),
    description: asString(record.description),
  };
}

/** Whether the Details tab changed who the workflow is assigned to. */
export function hasRoleChange(workflow: WorkflowDetail, roleIds: readonly string[]) {
  const assigned = workflow.assignedRoles.map((role) => role.id);
  return assigned.length !== roleIds.length || assigned.some((id) => !roleIds.includes(id));
}

export function normalizeWorkflowDetail(payload: unknown): WorkflowDetail {
  const record = requireRecord(payload, "workflow");
  const summary = normalizeWorkflowSummary(record);
  const rawSteps = readRecords(record.steps);
  const edges = readRecords(record.edges);
  const entryKey = asString(record.entryStepKey);
  const budget = isObject(record.budget) ? record.budget : {};
  const shownSteps = orderSteps(rawSteps, edges, entryKey).filter(
    (rawStep) => !(rawStep.key === END_STEP_KEY && rawStep.type === "terminal"),
  );
  const orchestrationStep = rawSteps.find(isOrchestrationStep);
  const backendDefinition: WorkflowBackendDefinition = {
    // The backend derives a workflow's type from its definition (its registry's code).
    workflowTypeId: asString(record.workflowType),
    entryStepId: entryKey || null,
    inputDefinitions: isObject(record.inputDefinitions) ? record.inputDefinitions : {},
    budget,
    steps: rawSteps,
    edges,
    stepsById: Object.fromEntries(
      shownSteps.map((rawStep) => [
        asString(rawStep.key),
        { ...rawStep, stepId: asString(rawStep.key) },
      ]),
    ),
  };
  return {
    ...summary,
    maxTokens: readOptionalNumber(budget.maxTokens),
    steps: shownSteps.map((rawStep) => toStep(rawStep, edges)),
    runState: "idle",
    successRatePercent: null,
    versions: summary.version
      ? [
          {
            version: summary.version,
            publishedAt: asString(record.updatedAt),
            note: "Published version",
          },
        ]
      : [],
    backendDefinition,
    orchestration: orchestrationStep ? readOrchestration(orchestrationStep) : null,
  };
}

// ---------- Writing ----------

/** Keys for the builder's steps: a stored step keeps its key while its title is unchanged. */
function assignStepKeys(
  steps: readonly WorkflowStepDraft[],
  stepsById: WorkflowBackendDefinition["stepsById"],
): string[] {
  const taken = new Set<string>([END_STEP_KEY]);
  return steps.map((step) => {
    const stored = step.id ? stepsById[step.id] : undefined;
    const title = step.title.trim();
    const isUnchanged =
      stored && step.id && (title === toStepTitle(step.id) || title === stored.question);
    const base = isUnchanged ? (step.id as string) : toStepKey(title);
    let key = base;
    for (let copy = 2; taken.has(key); copy += 1) key = `${base}-${copy}`;
    taken.add(key);
    return key;
  });
}

const UNSUPPORTED_STEP_TYPES: Partial<Record<WorkflowStepType, string>> = {
  trigger: "A trigger step",
  orchestration: "An orchestration step in a step-by-step workflow",
};

/** A condition step: decided by its agent (`agentic_router`) or a variable's value (`router`). */
function buildConditionStep(
  step: WorkflowStepDraft,
  key: string,
  reads: string[],
  writes: string[],
): Record<string, unknown> {
  const routing = step.routing ?? { mode: "agent", variable: "" };
  if (routing.mode === "variable") {
    const variable = routing.variable.trim();
    return { key, type: "router", reads: variable ? [variable] : [], writes: [] };
  }
  const agentId = step.subtitle.trim();
  return { key, type: "agentic_router", ...(agentId ? { agentId } : {}), reads, writes };
}

/**
 * A condition step's edges: one per branch. A branch to the step itself or an earlier one is a
 * loop, and carries its maximum number of iterations.
 */
function buildBranchEdges(
  step: WorkflowStepDraft,
  key: string,
  stepIndex: number,
  keyOfDraft: ReadonlyMap<string, { key: string; index: number }>,
  endKey: string,
): Record<string, unknown>[] {
  return (step.branches ?? []).flatMap((branch) => {
    const target =
      branch.targetKey === END_BRANCH_TARGET
        ? { key: endKey, index: Number.POSITIVE_INFINITY }
        : keyOfDraft.get(branch.targetKey);
    if (!target) return [];
    const isLoop = target.index <= stepIndex;
    const maxIterations = Number(branch.maxIterations.trim());
    return [
      {
        from: key,
        to: target.key,
        ...(branch.isDefault ? { default: true } : { when: branch.label.trim() }),
        ...(isLoop && branch.maxIterations.trim() !== "" ? { maxIterations } : {}),
      },
    ];
  });
}

/** Builder steps → the backend's `steps`, `edges` and `entryStepKey`: one chain, then the end. */
export function buildStepGraph(
  steps: readonly WorkflowStepDraft[],
  stepsById: WorkflowBackendDefinition["stepsById"],
): { entryStepKey: string; steps: Record<string, unknown>[]; edges: Record<string, unknown>[] } {
  for (const step of steps) {
    const unsupported = UNSUPPORTED_STEP_TYPES[step.type];
    if (unsupported) throw notSupported(unsupported);
  }
  const keys = assignStepKeys(steps, stepsById);
  const plans = planSteps(steps, stepsById);
  // A new step's default variable is named after its id; it follows the step to its key.
  const renamed = new Map<string, string>();
  plans.forEach((plan, index) => {
    if (!plan.step.id) {
      renamed.set(
        defaultOutputVariable(toStepId(plan.step), plan.step.type),
        defaultOutputVariable(keys[index], plan.step.type),
      );
    }
  });
  const rename = (value: unknown) => renamed.get(asString(value)) ?? asString(value);
  // Reading one parallel agent's reply (`<step>.<agent>`) means reading the step's reply: the
  // backend joins the agents' replies under the step's variable.
  const agentReadTargets = new Map<string, string>();
  plans.forEach((plan) => {
    plan.agentIds.forEach((agentId) => {
      agentReadTargets.set(`${plan.stepId}.${agentId}`, rename(plan.writes[0]));
    });
  });

  let previousWrites: string[] = [];
  const graphSteps = plans.map((plan, index) => {
    const { step, agentIds } = plan;
    const key = keys[index];
    const reads = [
      ...new Set(plan.reads.map((read) => agentReadTargets.get(read) ?? rename(read))),
    ].filter(Boolean);
    const writes = plan.writes.map(rename).filter(Boolean);
    if (step.type === "end") {
      return { key, type: "terminal", reads: previousWrites, writes: [] };
    }
    previousWrites = carryForward(previousWrites, step, writes);
    if (step.type === "approval") {
      // A question for a person: its title is the fixed question, it reads nothing, and the
      // answer is kept in a variable. Choices saved with the step (the builder can't edit them
      // yet) are kept.
      const options = asArray(plan.storedStep?.options);
      return {
        key,
        type: "human_input",
        question: step.title.trim(),
        ...(options.length > 0 ? { options } : {}),
        reads: [],
        writes,
      };
    }
    if (step.type === "condition") return buildConditionStep(step, key, reads, writes);
    if (step.type === "agent") {
      return {
        key,
        type: "agent",
        ...(agentIds[0] ? { agentId: agentIds[0] } : {}),
        ...(agentIds.length > 1 ? { parallelAgentIds: agentIds } : {}),
        reads,
        writes,
      };
    }
    const toolId = step.subtitle.trim();
    return { key, type: "tool", ...(toolId ? { toolId } : {}), reads, writes };
  });

  const endsItself = graphSteps.at(-1)?.type === "terminal";
  const allSteps: Record<string, unknown>[] = endsItself
    ? graphSteps
    : [...graphSteps, { key: END_STEP_KEY, type: "terminal", reads: previousWrites, writes: [] }];
  const endKey = asString(allSteps.at(-1)?.key);
  const keyOfDraft = new Map(
    plans.map((plan, index) => [plan.step.draftKey, { key: keys[index], index }]),
  );
  // Each step leads to the next one, except a condition step, which leads where its branches say.
  const edges = allSteps.slice(0, -1).flatMap((graphStep, index) => {
    const step = plans[index]?.step;
    const key = asString(graphStep.key);
    if (step?.type === "condition") return buildBranchEdges(step, key, index, keyOfDraft, endKey);
    if (graphStep.type === "terminal") return [];
    return [{ from: key, to: asString(allSteps[index + 1].key) }];
  });
  return { entryStepKey: asString(allSteps[0].key), steps: allSteps, edges };
}

/**
 * An orchestration workflow: its one orchestration step, with only the settings its type takes
 * (the registry's roles, limits and features), then the end. It reads every workflow input.
 */
export function buildOrchestrationGraph(
  settings: OrchestrationSettings,
  workflowType: WorkflowType,
  definition: WorkflowBackendDefinition,
) {
  const key = settings.stepKey || toStepKey(workflowType.code);
  const stored = definition.stepsById[key];
  const output =
    readOutputVariable(asArray(stored?.writes)) || defaultOutputVariable(key, "orchestration");
  const takesResponsibilities = hasFeature(workflowType, "responsibilities");
  const roles = workflowType.roles.flatMap((role) => {
    const agentId = settings.roles[role.field]?.trim();
    return agentId ? [[role.field, agentId] as const] : [];
  });
  const limits = workflowType.limits.flatMap((limit) => {
    const value = settings.limits[limit.field]?.trim();
    return value ? [[limit.field, Number(value)] as const] : [];
  });
  const routes = settings.handoffs.filter((route) => route.from && route.to.length > 0);
  const step = {
    key,
    type: workflowType.code,
    participants: settings.participants
      .filter((participant) => participant.agentId)
      .map((participant) => ({
        agentId: participant.agentId,
        ...(takesResponsibilities && participant.responsibility.trim()
          ? { responsibility: participant.responsibility.trim() }
          : {}),
      })),
    ...Object.fromEntries(roles),
    ...Object.fromEntries(limits),
    ...(hasFeature(workflowType, "start_agent") && settings.startAgentId
      ? { startAgentId: settings.startAgentId }
      : {}),
    ...(hasFeature(workflowType, "handoff_routes") && routes.length > 0
      ? {
          handoffs: routes.map((route) => ({
            from: route.from,
            to: route.to,
            ...(route.description.trim() ? { description: route.description.trim() } : {}),
          })),
        }
      : {}),
    reads: Object.keys(definition.inputDefinitions),
    writes: [output],
  };
  return {
    entryStepKey: key,
    steps: [step, { key: END_STEP_KEY, type: "terminal", reads: [output], writes: [] }],
    edges: [{ from: key, to: END_STEP_KEY }],
  };
}

/** The Details tab's token limit; blank removes the workflow's own limit. */
function withTokenLimit(budget: Record<string, unknown>, formValue: string) {
  const others = Object.fromEntries(
    Object.entries(budget).filter(([limitName]) => limitName !== "maxTokens"),
  );
  return formValue.trim() === "" ? others : { ...others, maxTokens: Number(formValue) };
}

type WorkflowChanges =
  | { steps: readonly WorkflowStepDraft[]; workflowTypeId: string }
  | { orchestration: OrchestrationSettings; workflowType: WorkflowType }
  | { details: WorkflowDetailsFormValues };

/** `PUT` replaces the whole workflow, so everything it holds is sent. */
export function buildUpdatePayload(workflow: WorkflowDetail, changes: WorkflowChanges) {
  const definition = workflow.backendDefinition;
  const graph =
    "steps" in changes
      ? buildStepGraph(changes.steps, definition.stepsById)
      : "orchestration" in changes
        ? buildOrchestrationGraph(changes.orchestration, changes.workflowType, definition)
        : {
            entryStepKey: definition.entryStepId,
            steps: definition.steps,
            edges: definition.edges,
          };
  const details = "details" in changes ? changes.details : workflow;
  const budget =
    "details" in changes
      ? withTokenLimit(definition.budget, changes.details.maxTokens)
      : definition.budget;
  return {
    name: details.name.trim(),
    description: details.description.trim(),
    ...graph,
    inputDefinitions: definition.inputDefinitions,
    ...(Object.keys(budget).length > 0 ? { budget } : {}),
    // Left out, the backend keeps the assignment as it is (step saves never change it).
    // A workflow in a phase takes the phase's roles: only an older one, in no phase, has roles of its own.
    ...("details" in changes &&
    workflow.phase === null &&
    hasRoleChange(workflow, changes.details.assignedRoleIds)
      ? { assignedRoleIds: changes.details.assignedRoleIds }
      : {}),
  };
}

/** The backend's list of problems, as one message ("workflow definition is invalid" says little). */
function describeInvalidWorkflow(error: unknown): AppError {
  const appError = toAppError(error);
  const problems = Object.values(appError.fieldErrors ?? {});
  if (appError.code !== "VALIDATION_ERROR" || problems.length === 0) return appError;
  return new AppError("VALIDATION_ERROR", problems.join(" "), appError.cause, appError.fieldErrors);
}

/** A change that may already be in place (409 Conflict) is not a failure. */
async function ignoreConflict(change: Promise<unknown>): Promise<void> {
  try {
    await change;
  } catch (thrownError) {
    const appError = toAppError(thrownError);
    const status = isObject(appError.cause) ? appError.cause.status : null;
    if (status !== 409) throw describeInvalidWorkflow(thrownError);
  }
}

/** Publishes the saved draft; nothing happens when it is already the published version. */
function publishWorkflow(projectId: string, workflowId: string): Promise<void> {
  return ignoreConflict(
    apiRequest(workflowsPath(projectId, workflowId, "/publish"), { method: "POST" }),
  );
}

async function replaceWorkflow(
  projectId: string,
  workflow: WorkflowDetail,
  changes: WorkflowChanges,
): Promise<WorkflowDetail> {
  let payload: unknown;
  try {
    payload = await updateVersioned(
      workflowsPath(projectId, workflow.id),
      buildUpdatePayload(workflow, changes),
      { method: "PUT" },
    );
  } catch (thrownError) {
    throw describeInvalidWorkflow(thrownError);
  }
  if (workflow.status !== "active") return normalizeWorkflowDetail(payload);
  await publishWorkflow(projectId, workflow.id);
  return fetchWorkflowDetail(projectId, workflow.id);
}

// ---------- Requests ----------

export async function fetchWorkflows(projectId: string): Promise<WorkflowSummary[]> {
  return (await fetchAllItems(workflowsPath(projectId))).map(normalizeWorkflowSummary);
}

export async function fetchWorkflowDetail(
  projectId: string,
  workflowId: string,
): Promise<WorkflowDetail> {
  return normalizeWorkflowDetail(await apiRequest(workflowsPath(projectId, workflowId)));
}

/** The workflow types this backend implements, with the settings each one takes. */
export async function fetchWorkflowTypes(projectId: string): Promise<WorkflowType[]> {
  const payload = await apiRequest(`/projects/${encodeURIComponent(projectId)}/workflow-types`);
  return asArray(payload).map(normalizeWorkflowType);
}

/** Every project role, for the "Assigned roles" field. */
export async function fetchWorkflowRoleOptions(projectId: string): Promise<WorkflowRoleOption[]> {
  const payload = await apiRequest(`${workflowsPath(projectId)}/role-options`);
  return readRecords(isObject(payload) ? payload.items : []).map(toRoleOption);
}

/** A new workflow starts as a draft holding only its end step: the backend needs one step. */
export async function createWorkflow(
  projectId: string,
  formValues: CreateWorkflowFormValues,
): Promise<WorkflowDetail> {
  const payload = await apiRequest(workflowsPath(projectId), {
    method: "POST",
    body: {
      name: formValues.name.trim(),
      description: formValues.description.trim(),
      phaseId: formValues.phaseId,
      entryStepKey: END_STEP_KEY,
      steps: [{ key: END_STEP_KEY, type: "terminal" }],
      edges: [],
    },
  });
  return normalizeWorkflowDetail(payload);
}

/** The backend copies the whole definition; only the copy's name and the phase it goes into are sent. */
export async function duplicateWorkflow(
  projectId: string,
  workflowId: string,
  name: string,
  phaseId: string,
): Promise<WorkflowDetail> {
  const payload = await apiRequest(workflowsPath(projectId, workflowId, "/duplicate"), {
    method: "POST",
    body: { name, phaseId },
  });
  return normalizeWorkflowDetail(payload);
}

/** Activating publishes the saved definition first (only published workflows can run). */
export async function updateWorkflowStatus(
  projectId: string,
  workflowId: string,
  status: WorkflowStatus,
): Promise<WorkflowDetail> {
  if (status === "active") await publishWorkflow(projectId, workflowId);
  const action = status === "active" ? "/activate" : "/pause";
  await ignoreConflict(
    apiRequest(workflowsPath(projectId, workflowId, action), { method: "POST" }),
  );
  return fetchWorkflowDetail(projectId, workflowId);
}

export async function deleteWorkflow(projectId: string, workflowId: string): Promise<void> {
  await apiRequest(workflowsPath(projectId, workflowId), { method: "DELETE" });
}

/** Saves the builder's steps. The workflow type only decides what the builder allows. */
export async function saveWorkflowSteps(
  projectId: string,
  workflow: WorkflowDetail,
  steps: readonly WorkflowStepDraft[],
  workflowTypeId: string,
): Promise<WorkflowDetail> {
  const saved = await replaceWorkflow(projectId, workflow, { steps, workflowTypeId });
  return {
    ...saved,
    backendDefinition: { ...saved.backendDefinition, workflowTypeId },
  };
}

/** Saves an orchestration workflow's settings (participants, roles, limits, routes). */
export async function saveWorkflowOrchestration(
  projectId: string,
  workflow: WorkflowDetail,
  orchestration: OrchestrationSettings,
  workflowType: WorkflowType,
): Promise<WorkflowDetail> {
  return replaceWorkflow(projectId, workflow, { orchestration, workflowType });
}

/** Renames the workflow or changes its description or token limit (Details tab). */
export async function saveWorkflowDetails(
  projectId: string,
  workflow: WorkflowDetail,
  details: WorkflowDetailsFormValues,
): Promise<WorkflowDetail> {
  return replaceWorkflow(projectId, workflow, { details });
}

/** `{ valid, issues: [{ code, path, message }] }`; an issue naming a step is pinned to it. */
function toValidationResult(
  record: Record<string, unknown>,
  workflow: WorkflowDetail,
): WorkflowValidationResult {
  const storedKeys = workflow.backendDefinition.steps.map((step) => asString(step.key));
  const shownKeys = new Set(workflow.steps.map((step) => step.id));
  const toIssue = (issue: Record<string, unknown>): WorkflowValidationIssue => {
    // A path names its step by key (`steps[review]`) or by position (`steps[0].agentId`).
    const reference = /steps\[([^\]]+)\]/.exec(asString(issue.path))?.[1] ?? "";
    const key = /^\d+$/.test(reference) ? (storedKeys[Number(reference)] ?? "") : reference;
    return {
      stepDraftKey: shownKeys.has(key) ? key : null,
      message: asString(issue.message),
    };
  };
  return {
    isValid: asBoolean(record.valid),
    issues: readRecords(record.issues).map(toIssue),
    warnings: readRecords(record.warnings).map(toIssue),
  };
}

/** Validates the saved workflow (not unsaved builder changes). */
export async function validateSavedWorkflow(
  projectId: string,
  workflow: WorkflowDetail,
): Promise<WorkflowValidationResult> {
  const payload = await apiRequest(workflowsPath(projectId, workflow.id, "/validate"), {
    method: "POST",
  });
  return toValidationResult(isObject(payload) ? payload : {}, workflow);
}

/**
 * The backend has no dry-run endpoint: the saved workflow is validated, and the planned steps are
 * its chain in order. Nothing is executed.
 */
export async function dryRunSavedWorkflow(
  projectId: string,
  workflow: WorkflowDetail,
): Promise<WorkflowDryRunResult> {
  const result = await validateSavedWorkflow(projectId, workflow);
  return {
    ...result,
    plannedStepIds: result.isValid ? workflow.steps.map((step) => step.id) : [],
  };
}
