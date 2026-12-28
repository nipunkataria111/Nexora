import { asArray, asString } from "../../utils/guards";
import type { WorkflowBackendDefinition, WorkflowStepDraft } from "./types";
import { getStepAgentIds } from "./workflowParallelAgents";

/**
 * Data flow between steps. A step's reply is kept under its `writes` keys, and a step receives
 * the keys in its `reads`. Writes always follow the step's output variable (its default when
 * none). Reads are either automatic (the nearest step before that produces something, plus the
 * answers to questions asked since) or what the user picked under "Reads from"
 * (`WorkflowStepDraft.readsFrom`).
 */

type StoredSteps = WorkflowBackendDefinition["stepsById"];

export function toStepId(step: Pick<WorkflowStepDraft, "id" | "draftKey">): string {
  return step.id ?? `step-${step.draftKey}`;
}

/** A step can write several variables; the builder edits the first. */
export function readOutputVariable(storedWrites: readonly unknown[]): string {
  return asString(storedWrites[0]);
}

/**
 * The backend keeps an agent's reply under the step's `writes` keys, and none means it is dropped
 * (or goes to the backend's default key). An untouched output variable sends the stored `writes`
 * back as they are, so steps that write several variables keep them all; an edited one replaces
 * them with the one name, or none when cleared.
 */
function buildWrites(step: WorkflowStepDraft, storedStep: Record<string, unknown> | undefined) {
  const storedWrites = asArray(storedStep?.writes);
  if (step.outputVariable === readOutputVariable(storedWrites)) return storedWrites;
  const outputVariable = step.outputVariable.trim();
  return outputVariable ? [outputVariable] : [];
}

/** Step types that produce something (a reply, or a person's answer) that can be passed on. */
const PRODUCING_STEP_TYPES: ReadonlySet<WorkflowStepDraft["type"]> = new Set([
  "agent",
  "tool",
  "integration",
  "approval",
]);

/** `step-draft-a1` → `step_draft_a1_result` (a question: `…_answer`), a valid variable name. */
export function defaultOutputVariable(stepId: string, stepType: WorkflowStepDraft["type"]): string {
  const suffix = stepType === "approval" ? "answer" : "result";
  const name = `${stepId}_${suffix}`.replace(/[^A-Za-z0-9_]/g, "_");
  return /^[A-Za-z_]/.test(name) ? name : `_${name}`;
}

/**
 * What the next step reads automatically after `step`: a reply replaces what was carried so far;
 * a person's answer is added to it, so the step after a question still reads the work before it.
 */
export function carryForward<Item>(
  carried: readonly Item[],
  step: Pick<WorkflowStepDraft, "type">,
  produced: readonly Item[],
): Item[] {
  if (produced.length === 0) return [...carried];
  return step.type === "approval" ? [...carried, ...produced] : [...produced];
}

/** Something a later step can read: a step's reply, or one parallel agent's reply. */
export interface ReadSource {
  /** `draftKey` for a step, `draftKey#agentId` for one of a parallel step's agents. */
  id: string;
  draftKey: string;
  /** Set for one of a parallel step's agents. */
  agentId?: string;
  /** The keys reading this source adds to `reads`. */
  keys: string[];
}

export interface StepPlan {
  step: WorkflowStepDraft;
  stepId: string;
  storedStep: Record<string, unknown> | undefined;
  /** The step's picked agents (agent steps only). */
  agentIds: string[];
  writes: unknown[];
  /** Everything the step produces: its `writes`, and `<stepId>.<agentId>` per parallel agent. */
  keys: string[];
  sources: ReadSource[];
  reads: string[];
}

export function toAgentSourceId(draftKey: string, agentId: string): string {
  return `${draftKey}#${agentId}`;
}

function unique(keys: readonly string[]): string[] {
  return [...new Set(keys)];
}

/**
 * Plans every step's `writes` and `reads`, in the builder's order.
 *
 * Automatic reads (`readsFrom` not set): stored reads are kept, except keys that only this step or
 * a later one writes (left over from an earlier order), plus what the nearest producing step
 * before it wrote. Keys no step writes (workflow inputs such as `prd`) stay.
 *
 * Picked reads: the picked sources that are still before the step (a source that was removed or
 * moved later is ignored), plus the workflow inputs it already read. When none is left, the step
 * reads the nearest producing step before it, as it would automatically. A parallel step whose
 * agents are all picked is read whole (its `writes` too).
 */
export function planSteps(steps: readonly WorkflowStepDraft[], stepsById: StoredSteps): StepPlan[] {
  const plans = steps.map((step) => {
    const stepId = toStepId(step);
    const storedStep = step.id ? stepsById[step.id] : undefined;
    const agentIds =
      step.type === "agent"
        ? getStepAgentIds(step)
            .map((agentId) => agentId.trim())
            .filter(Boolean)
        : [];
    const builtWrites = buildWrites(step, storedStep);
    const writes =
      builtWrites.length === 0 && PRODUCING_STEP_TYPES.has(step.type)
        ? [defaultOutputVariable(stepId, step.type)]
        : builtWrites;
    const writeKeys = writes.map((value) => asString(value)).filter(Boolean);
    const isParallel = agentIds.length > 1;
    const agentSources: ReadSource[] = isParallel
      ? agentIds.map((agentId) => ({
          id: toAgentSourceId(step.draftKey, agentId),
          draftKey: step.draftKey,
          agentId,
          keys: [`${stepId}.${agentId}`],
        }))
      : [];
    const sources: ReadSource[] = isParallel
      ? agentSources
      : writeKeys.length > 0
        ? [{ id: step.draftKey, draftKey: step.draftKey, keys: writeKeys }]
        : [];
    return {
      step,
      stepId,
      storedStep,
      agentIds,
      writes,
      keys: [...writeKeys, ...agentSources.flatMap((source) => source.keys)],
      sources,
      reads: [] as string[],
    };
  });

  const allKeys = new Set(plans.flatMap((plan) => plan.keys));
  const earlierKeys = new Set<string>();
  const earlierPlans: StepPlan[] = [];
  let previousKeys: string[] = [];

  for (const plan of plans) {
    const storedReads = asArray(plan.storedStep?.reads)
      .map((value) => asString(value))
      .filter(Boolean);
    if (plan.step.readsFrom === undefined) {
      const kept = storedReads.filter((key) => earlierKeys.has(key) || !allKeys.has(key));
      plan.reads = unique([...kept, ...previousKeys]);
    } else {
      const picked = new Set(plan.step.readsFrom);
      const pickedKeys = earlierPlans.flatMap((earlier) => {
        const pickedSources = earlier.sources.filter((source) => picked.has(source.id));
        if (pickedSources.length === 0) return [];
        const isWholeParallelStep =
          earlier.agentIds.length > 1 && pickedSources.length === earlier.sources.length;
        const writeKeys = isWholeParallelStep
          ? earlier.writes.map((value) => asString(value)).filter(Boolean)
          : [];
        return [...writeKeys, ...pickedSources.flatMap((source) => source.keys)];
      });
      const inputs = storedReads.filter((key) => !allKeys.has(key));
      plan.reads = unique([...inputs, ...(pickedKeys.length > 0 ? pickedKeys : previousKeys)]);
    }
    plan.keys.forEach((key) => earlierKeys.add(key));
    previousKeys = carryForward(previousKeys, plan.step, plan.keys);
    earlierPlans.push(plan);
  }
  return plans;
}

/** One choice under "Reads from". */
export interface ReadSourceOption extends ReadSource {
  stepTitle: string;
  /** The agent whose reply this is ("" for a tool or integration step). */
  performerId: string;
}

/**
 * What the step at `draftKey` can read (the sources of the steps before it), and which of them it
 * reads now. With nothing picked, `selectedIds` is empty and the step reads `fallbackIds` (the
 * nearest producing step before it).
 */
export function describeStepReads(
  steps: readonly WorkflowStepDraft[],
  stepsById: StoredSteps,
  draftKey: string,
): { options: ReadSourceOption[]; selectedIds: string[]; fallbackIds: string[] } {
  const plans = planSteps(steps, stepsById);
  const stepIndex = plans.findIndex((plan) => plan.step.draftKey === draftKey);
  if (stepIndex === -1) return { options: [], selectedIds: [], fallbackIds: [] };
  const earlierPlans = plans.slice(0, stepIndex);
  const options = earlierPlans.flatMap((plan) =>
    plan.sources.map((source) => ({
      ...source,
      stepTitle: plan.step.title.trim() || plan.stepId,
      performerId: source.agentId ?? (plan.step.type === "agent" ? (plan.agentIds[0] ?? "") : ""),
    })),
  );
  const fallbackIds = earlierPlans.reduce<string[]>(
    (carried, plan) =>
      carryForward(
        carried,
        plan.step,
        plan.sources.map((source) => source.id),
      ),
    [],
  );
  const { step, reads } = plans[stepIndex];
  if (step.readsFrom !== undefined) {
    const pickedIds = new Set(step.readsFrom);
    return {
      options,
      selectedIds: options.filter((option) => pickedIds.has(option.id)).map((option) => option.id),
      fallbackIds,
    };
  }
  // Automatic: a source is read when the step reads one of its keys (or its step's writes).
  const readKeys = new Set(reads);
  const selectedIds = earlierPlans.flatMap((plan) => {
    const readsWholeStep =
      plan.agentIds.length > 1 && plan.writes.some((value) => readKeys.has(asString(value)));
    return plan.sources
      .filter((source) => readsWholeStep || source.keys.some((key) => readKeys.has(key)))
      .map((source) => source.id);
  });
  return { options, selectedIds, fallbackIds };
}
