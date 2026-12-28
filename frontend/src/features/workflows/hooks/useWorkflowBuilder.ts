import { nanoid } from "@reduxjs/toolkit";
import { useEffect, useMemo, useRef, useState } from "react";
import { reportError, toAppError, type SerializedAppError } from "../../../errors";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { selectActiveProjectId } from "../../projects";
import { dryRunSavedWorkflow, END_BRANCH_TARGET, validateSavedWorkflow } from "../api/workflowsApi";
import {
  loadWorkflowTypes,
  saveOrchestration,
  saveSteps,
  selectWorkflowTypes,
  selectWorkflowTypesStatus,
} from "../store/workflowsSlice";
import type {
  OrchestrationSettings,
  WorkflowBranchDraft,
  WorkflowDetail,
  WorkflowRouting,
  WorkflowRunState,
  WorkflowStep,
  WorkflowStepDraft,
  WorkflowStepRunState,
  WorkflowStepType,
  WorkflowValidationIssue,
  WorkflowValidationResult,
} from "../types";
import { OUTPUT_VARIABLE_LABELS, WORKFLOW_STEP_TYPE_DISPLAY } from "../workflowLabels";
import {
  getStepAgentIds,
  isConcurrentWorkflowType,
  isParallelStep,
  withAgentIds,
} from "../workflowParallelAgents";
import { describeStepReads } from "../workflowStepReads";
import { validateOutputVariable } from "./workflowFormValidation";

export type StepMoveDirection = "earlier" | "later";

function toDrafts(steps: readonly WorkflowStep[]): WorkflowStepDraft[] {
  return steps.map(
    ({ id, type, title, subtitle, parallelAgentIds, outputVariable, routing, branches }) => ({
      id,
      draftKey: id,
      type,
      title,
      subtitle,
      parallelAgentIds,
      outputVariable,
      ...(routing ? { routing } : {}),
      ...(branches ? { branches } : {}),
    }),
  );
}

function emptyOrchestration(): OrchestrationSettings {
  return { stepKey: "", participants: [], roles: {}, limits: {}, startAgentId: "", handoffs: [] };
}

function sameJson(first: unknown, second: unknown): boolean {
  return JSON.stringify(first) === JSON.stringify(second);
}

/** A typed limit or loop count: blank, or a whole number of at least 1. */
export function isWholeNumberOrBlank(value: string): boolean {
  return value.trim() === "" || /^[1-9]\d*$/.test(value.trim());
}

function toRunStates(steps: readonly WorkflowStep[]): Record<string, WorkflowStepRunState> {
  return Object.fromEntries(steps.map((step) => [step.id, step.runState]));
}

function isFixedStep(step: WorkflowStepDraft | undefined): boolean {
  return Boolean(step && WORKFLOW_STEP_TYPE_DISPLAY[step.type].isFixed);
}

function areStepsEqual(
  firstSteps: readonly WorkflowStepDraft[],
  secondSteps: readonly WorkflowStepDraft[],
) {
  return (
    firstSteps.length === secondSteps.length &&
    firstSteps.every((step, stepIndex) => {
      const otherStep = secondSteps[stepIndex];
      return (
        step.draftKey === otherStep.draftKey &&
        step.type === otherStep.type &&
        step.title === otherStep.title &&
        step.subtitle === otherStep.subtitle &&
        step.outputVariable === otherStep.outputVariable &&
        step.parallelAgentIds.join() === otherStep.parallelAgentIds.join() &&
        (step.readsFrom?.join() ?? null) === (otherStep.readsFrom?.join() ?? null) &&
        sameJson(step.routing ?? null, otherStep.routing ?? null) &&
        sameJson(step.branches ?? null, otherStep.branches ?? null)
      );
    })
  );
}

function buildNewStep(stepType: WorkflowStepType, title?: string): WorkflowStepDraft {
  return {
    id: null,
    draftKey: `draft-${nanoid()}`,
    type: stepType,
    title: title ?? `New ${WORKFLOW_STEP_TYPE_DISPLAY[stepType].label.toLowerCase()} step`,
    subtitle: "",
    parallelAgentIds: [],
    outputVariable: "",
    // A new condition step: its agent decides, and it has no branches until some are added.
    ...(stepType === "condition"
      ? { routing: { mode: "agent" as const, variable: "" }, branches: [] }
      : {}),
  };
}

/** One step per agent: how a non-concurrent workflow runs a parallel step's agents. */
function toSequentialSteps(steps: readonly WorkflowStepDraft[]): WorkflowStepDraft[] {
  return steps.flatMap((step) => {
    if (!isParallelStep(step)) return [step];
    const [firstAgentId, ...otherAgentIds] = step.parallelAgentIds;
    return [
      withAgentIds(step, [firstAgentId]),
      ...otherAgentIds.map((agentId) => withAgentIds(buildNewStep("agent", step.title), [agentId])),
    ];
  });
}

/**
 * Builder tab state: an editable copy of the steps and the workflow type (Save / Discard),
 * edit-mode selection, parallel agents for concurrent workflows, and backend validation and dry
 * runs (Test run) of the saved workflow.
 */
export function useWorkflowBuilder(
  workflow: WorkflowDetail,
  {
    startInEditMode = false,
    initialTypeId = "",
  }: {
    startInEditMode?: boolean;
    /** The type picked when the workflow was created (it holds no steps yet, so none is saved). */
    initialTypeId?: string;
  } = {},
) {
  const dispatch = useAppDispatch();
  const savedSteps = useMemo(() => toDrafts(workflow.steps), [workflow.steps]);
  const savedTypeId = workflow.backendDefinition.workflowTypeId;
  const savedOrchestration = useMemo(
    () => workflow.orchestration ?? emptyOrchestration(),
    [workflow.orchestration],
  );
  const isNewWorkflow = workflow.steps.every((step) => step.type === "end");
  const [draftSteps, setDraftSteps] = useState(savedSteps);
  const [draftTypeId, setDraftTypeId] = useState(
    isNewWorkflow && initialTypeId ? initialTypeId : savedTypeId,
  );
  const [draftOrchestration, setDraftOrchestration] = useState(savedOrchestration);
  const [validationWarnings, setValidationWarnings] = useState<WorkflowValidationIssue[]>([]);
  const [stepRunStates, setStepRunStates] = useState(() => toRunStates(workflow.steps));
  // A test run is a dry run that executes nothing, so it doesn't change the run state.
  const [runState] = useState<WorkflowRunState>(workflow.runState);
  const [isEditMode, setIsEditMode] = useState(startInEditMode);
  const [selectedStepKey, setSelectedStepKey] = useState<string | null>(null);
  const [validationIssues, setValidationIssues] = useState<WorkflowValidationIssue[]>([]);
  const [isValidating, setIsValidating] = useState(false);
  const [isDryRunning, setIsDryRunning] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const projectId = useAppSelector(selectActiveProjectId);
  const workflowTypes = useAppSelector(selectWorkflowTypes);
  const workflowTypesStatus = useAppSelector(selectWorkflowTypesStatus);

  // Types are global and cached: they say how the workflow is shown (steps, or a team of agents)
  // and what can be edited.
  useEffect(() => {
    if (workflowTypesStatus === "idle") void dispatch(loadWorkflowTypes());
  }, [dispatch, workflowTypesStatus]);

  // Stops an in-flight request from updating state after the builder unmounts.
  const isMountedRef = useRef(true);
  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const draftType = workflowTypes.find((workflowType) => workflowType.id === draftTypeId) ?? null;
  const isConcurrent = isConcurrentWorkflowType(draftType);
  const isOrchestration = draftType?.family === "orchestration";
  const isDirty =
    draftTypeId !== savedTypeId ||
    (isOrchestration
      ? !sameJson(draftOrchestration, savedOrchestration)
      : !areStepsEqual(draftSteps, savedSteps));
  const selectedIndex = draftSteps.findIndex((step) => step.draftKey === selectedStepKey);
  const selectedStep = draftSteps[selectedIndex] ?? null;
  const issueStepKeys = new Set(
    validationIssues.flatMap((issue) => (issue.stepDraftKey ? [issue.stepDraftKey] : [])),
  );
  // Only an edited output variable is checked: a stored one is sent back as it is.
  const outputVariableErrors = new Map(
    draftSteps.flatMap((step) => {
      const savedStep = savedSteps.find((candidate) => candidate.draftKey === step.draftKey);
      const outputVariableError =
        step.outputVariable === savedStep?.outputVariable
          ? undefined
          : validateOutputVariable(step.outputVariable);
      return outputVariableError ? [[step.draftKey, outputVariableError] as const] : [];
    }),
  );

  function editSteps(transform: (currentSteps: WorkflowStepDraft[]) => WorkflowStepDraft[]) {
    setDraftSteps(transform);
    setValidationIssues([]);
    setValidationWarnings([]);
  }

  // ---------- Orchestration workflows (Group Chat, Handoff, Magentic…) ----------

  function editOrchestration(transform: (current: OrchestrationSettings) => OrchestrationSettings) {
    setDraftOrchestration(transform);
    setValidationIssues([]);
    setValidationWarnings([]);
  }

  // ---------- Condition steps: routing, branches and loops ----------

  function setStepRouting(draftKey: string, routing: WorkflowRouting) {
    editStep(draftKey, (step) => ({ ...step, routing }));
  }

  function addBranch(draftKey: string) {
    editStep(draftKey, (step) => ({
      ...step,
      branches: [
        ...(step.branches ?? []),
        { label: "", targetKey: END_BRANCH_TARGET, isDefault: false, maxIterations: "" },
      ],
    }));
  }

  /** Only one branch can be the default: marking one unmarks the others. */
  function updateBranch(
    draftKey: string,
    branchIndex: number,
    changes: Partial<WorkflowBranchDraft>,
  ) {
    editStep(draftKey, (step) => ({
      ...step,
      branches: (step.branches ?? []).map((branch, index) =>
        index === branchIndex
          ? { ...branch, ...changes }
          : changes.isDefault
            ? { ...branch, isDefault: false }
            : branch,
      ),
    }));
  }

  function removeBranch(draftKey: string, branchIndex: number) {
    editStep(draftKey, (step) => ({
      ...step,
      branches: (step.branches ?? []).filter((_, index) => index !== branchIndex),
    }));
  }

  /** A branch to the condition step itself or an earlier step repeats part of the workflow. */
  function isLoopBranch(draftKey: string, targetKey: string): boolean {
    const targetIndex = draftSteps.findIndex((step) => step.draftKey === targetKey);
    const stepIndex = draftSteps.findIndex((step) => step.draftKey === draftKey);
    return targetIndex !== -1 && targetIndex <= stepIndex;
  }

  function editStep(draftKey: string, transform: (step: WorkflowStepDraft) => WorkflowStepDraft) {
    editSteps((currentSteps) =>
      currentSteps.map((step) => (step.draftKey === draftKey ? transform(step) : step)),
    );
  }

  function updateStep(
    draftKey: string,
    changes: Partial<Pick<WorkflowStepDraft, "title" | "subtitle" | "outputVariable">>,
  ) {
    editStep(draftKey, (step) => ({ ...step, ...changes }));
  }

  /** "Reads from": the earlier steps and parallel agents (source ids) the step receives. */
  function setStepReads(draftKey: string, sourceIds: readonly string[]) {
    editStep(draftKey, (step) => ({ ...step, readsFrom: [...sourceIds] }));
  }

  function findStepIndex(draftKey: string): number {
    return draftSteps.findIndex((step) => step.draftKey === draftKey);
  }

  /** Trigger stays first and End stays last; a parallel step moves with all its agents. */
  function canMoveStep(draftKey: string, direction: StepMoveDirection): boolean {
    const stepIndex = findStepIndex(draftKey);
    const step = draftSteps[stepIndex];
    const targetStep = draftSteps[direction === "earlier" ? stepIndex - 1 : stepIndex + 1];
    return Boolean(step && targetStep) && !isFixedStep(step) && !isFixedStep(targetStep);
  }

  function moveStep(draftKey: string, direction: StepMoveDirection) {
    if (!canMoveStep(draftKey, direction)) return;
    const stepIndex = findStepIndex(draftKey);
    const targetIndex = direction === "earlier" ? stepIndex - 1 : stepIndex + 1;
    editSteps((currentSteps) => {
      const nextSteps = [...currentSteps];
      [nextSteps[stepIndex], nextSteps[targetIndex]] = [
        nextSteps[targetIndex],
        nextSteps[stepIndex],
      ];
      return nextSteps;
    });
  }

  function removeStep(draftKey: string) {
    const step = draftSteps.find((candidate) => candidate.draftKey === draftKey);
    if (!step || isFixedStep(step)) return;
    editSteps((currentSteps) =>
      currentSteps.filter((candidate) => candidate.draftKey !== draftKey),
    );
    setSelectedStepKey(null);
  }

  function insertStep(newStep: WorkflowStepDraft, insertIndex: number) {
    editSteps((currentSteps) => {
      const nextSteps = [...currentSteps];
      nextSteps.splice(insertIndex, 0, newStep);
      return nextSteps;
    });
    setStepRunStates((currentStates) => ({ ...currentStates, [newStep.draftKey]: "pending" }));
    setSelectedStepKey(newStep.draftKey);
  }

  /** Inserts after the selected step, or just before End when End (or nothing) is selected. */
  function addStep(stepType: WorkflowStepType) {
    const endIndex = draftSteps.findIndex((step) => step.type === "end");
    const beforeEndIndex = endIndex === -1 ? draftSteps.length : endIndex;
    const afterSelectedIndex = selectedIndex + 1;
    const insertIndex =
      afterSelectedIndex > 0 && afterSelectedIndex <= beforeEndIndex
        ? afterSelectedIndex
        : beforeEndIndex;
    insertStep(buildNewStep(stepType), insertIndex);
  }

  // ---------- Parallel agents (concurrent workflows, agent steps) ----------

  /** Another agent runs the selected agent step at the same time. */
  const canAddParallelAgent = isConcurrent && selectedStep?.type === "agent";

  function addParallelAgent() {
    if (!canAddParallelAgent || !selectedStep) return;
    editStep(selectedStep.draftKey, (step) => withAgentIds(step, [...getStepAgentIds(step), ""]));
  }

  function changeStepAgent(draftKey: string, agentIndex: number, agentId: string) {
    editStep(draftKey, (step) =>
      withAgentIds(
        step,
        getStepAgentIds(step).map((currentId, index) =>
          index === agentIndex ? agentId : currentId,
        ),
      ),
    );
  }

  /** Removing down to one agent makes it the step's own agent again. */
  function removeParallelAgent(draftKey: string, agentIndex: number) {
    editStep(draftKey, (step) =>
      withAgentIds(
        step,
        getStepAgentIds(step).filter((_, index) => index !== agentIndex),
      ),
    );
  }

  /** Moves one agent out of a parallel step into its own step, right after it (same name). */
  function runAgentSeparately(draftKey: string, agentIndex: number) {
    const stepIndex = findStepIndex(draftKey);
    const step = draftSteps[stepIndex];
    if (!step || !isParallelStep(step)) return;
    const agentIds = getStepAgentIds(step);
    if (!agentIds[agentIndex]) return;
    editStep(draftKey, (currentStep) =>
      withAgentIds(
        currentStep,
        agentIds.filter((_, index) => index !== agentIndex),
      ),
    );
    insertStep(
      withAgentIds(buildNewStep("agent", step.title), [agentIds[agentIndex]]),
      stepIndex + 1,
    );
  }

  /**
   * Changing to a non-concurrent type gives each parallel agent its own step, in order. Changing
   * to an orchestration type starts its team with the agents the steps use.
   */
  function changeWorkflowType(nextTypeId: string) {
    setDraftTypeId(nextTypeId);
    const nextType = workflowTypes.find((workflowType) => workflowType.id === nextTypeId);
    if (nextType?.family === "orchestration") {
      if (draftOrchestration.participants.length === 0) {
        const agentIds = [
          ...new Set(
            draftSteps.flatMap((step) => (step.type === "agent" ? getStepAgentIds(step) : [])),
          ),
        ];
        editOrchestration((current) => ({
          ...current,
          participants: agentIds
            .filter(Boolean)
            .map((agentId) => ({ agentId, responsibility: "" })),
        }));
      }
      return;
    }
    if (!isConcurrentWorkflowType(nextType) && draftSteps.some(isParallelStep)) {
      editSteps(toSequentialSteps);
    }
  }

  function toggleEditMode() {
    setIsEditMode((wasEditing) => !wasEditing);
    setSelectedStepKey(null);
  }

  function discardChanges() {
    setDraftSteps(savedSteps);
    setDraftTypeId(savedTypeId);
    setDraftOrchestration(savedOrchestration);
    setValidationIssues([]);
    setValidationWarnings([]);
    setSelectedStepKey(null);
  }

  function reportActionError(thrownError: unknown, action: string) {
    const appError = toAppError(thrownError);
    if (appError.code === "UNAUTHORIZED") return;
    reportError(appError, { action });
    dispatch(toastShown(appError.message, "error"));
  }

  /** Validation and test runs check the saved workflow, so unsaved changes are saved first. */
  async function checkSavedWorkflow<TResult extends WorkflowValidationResult>({
    checkName,
    action,
    setIsChecking,
    runCheck,
    describePass,
  }: {
    checkName: string;
    action: string;
    setIsChecking: (isChecking: boolean) => void;
    runCheck: (activeProjectId: string) => Promise<TResult>;
    describePass: (result: TResult) => string;
  }) {
    if (isDirty) {
      dispatch(
        toastShown(`Save your changes first: the ${checkName} checks the saved workflow.`, "error"),
      );
      return;
    }
    if (!projectId) return;
    setIsChecking(true);
    try {
      const result = await runCheck(projectId);
      if (!isMountedRef.current) return;
      setValidationIssues(result.issues);
      setValidationWarnings(result.warnings);
      const issueCount = result.issues.length;
      const warningCount = result.warnings.length;
      const warningNote =
        warningCount > 0
          ? ` ${warningCount} warning${warningCount === 1 ? "" : "s"} to review.`
          : "";
      dispatch(
        result.isValid
          ? toastShown(describePass(result) + warningNote, "success")
          : toastShown(
              `The ${checkName} found ${issueCount} issue${issueCount === 1 ? "" : "s"} to fix.`,
              "error",
            ),
      );
    } catch (thrownError) {
      reportActionError(thrownError, action);
    } finally {
      if (isMountedRef.current) setIsChecking(false);
    }
  }

  function validate() {
    return checkSavedWorkflow({
      checkName: "validation",
      action: "workflows/validate",
      setIsChecking: setIsValidating,
      runCheck: (activeProjectId) => validateSavedWorkflow(activeProjectId, workflow),
      describePass: () => "Validation passed. The workflow is ready to run.",
    });
  }

  function dryRun() {
    return checkSavedWorkflow({
      checkName: "test run",
      action: "workflows/dryRun",
      setIsChecking: setIsDryRunning,
      runCheck: (activeProjectId) => dryRunSavedWorkflow(activeProjectId, workflow),
      describePass: ({ plannedStepIds }) =>
        `Test run passed: ${plannedStepIds.length} step${plannedStepIds.length === 1 ? "" : "s"} would run. Nothing was executed.`,
    });
  }

  async function saveTeam() {
    if (!draftType) return;
    const badLimit = draftType.limits.find(
      (limit) => !isWholeNumberOrBlank(draftOrchestration.limits[limit.field] ?? ""),
    );
    if (badLimit) {
      dispatch(toastShown(`${badLimit.name}: enter a whole number of at least 1.`, "error"));
      return;
    }
    setIsSaving(true);
    try {
      const savedWorkflow = await dispatch(
        saveOrchestration({
          workflowId: workflow.id,
          orchestration: draftOrchestration,
          workflowType: draftType,
        }),
      ).unwrap();
      if (!isMountedRef.current) return;
      setDraftOrchestration(savedWorkflow.orchestration ?? emptyOrchestration());
      setDraftSteps(toDrafts(savedWorkflow.steps));
      setDraftTypeId(savedWorkflow.backendDefinition.workflowTypeId);
      setValidationIssues([]);
      setValidationWarnings([]);
      setIsEditMode(false);
      dispatch(toastShown(`${savedWorkflow.name} saved.`, "success"));
    } catch (rejection) {
      const saveError = rejection as SerializedAppError;
      if (saveError.code !== "UNAUTHORIZED") dispatch(toastShown(saveError.message, "error"));
    } finally {
      if (isMountedRef.current) setIsSaving(false);
    }
  }

  async function save() {
    if (isOrchestration) return saveTeam();
    const badLoop = draftSteps.find((step) =>
      (step.branches ?? []).some((branch) => !isWholeNumberOrBlank(branch.maxIterations)),
    );
    if (badLoop) {
      setSelectedStepKey(badLoop.draftKey);
      dispatch(toastShown("Maximum iterations: enter a whole number of at least 1.", "error"));
      return;
    }
    const invalidStepKey = outputVariableErrors.keys().next().value;
    if (invalidStepKey) {
      setSelectedStepKey(invalidStepKey);
      dispatch(toastShown(OUTPUT_VARIABLE_LABELS.fixBeforeSaveError, "error"));
      return;
    }
    setIsSaving(true);
    try {
      const savedWorkflow = await dispatch(
        saveSteps({ workflowId: workflow.id, steps: draftSteps, workflowTypeId: draftTypeId }),
      ).unwrap();
      if (!isMountedRef.current) return;
      setDraftSteps(toDrafts(savedWorkflow.steps));
      setDraftTypeId(savedWorkflow.backendDefinition.workflowTypeId);
      setStepRunStates(toRunStates(savedWorkflow.steps));
      setSelectedStepKey(null);
      setValidationIssues([]);
      // Saving finishes the edit: the button goes back to "Edit mode".
      setIsEditMode(false);
      dispatch(toastShown(`${savedWorkflow.name} saved.`, "success"));
    } catch (rejection) {
      const saveError = rejection as SerializedAppError;
      if (saveError.code !== "UNAUTHORIZED") dispatch(toastShown(saveError.message, "error"));
    } finally {
      if (isMountedRef.current) setIsSaving(false);
    }
  }

  return {
    steps: draftSteps,
    stepRunStates,
    runState,
    isEditMode,
    toggleEditMode,
    selectedStep,
    selectedOutputVariableError: selectedStep
      ? outputVariableErrors.get(selectedStep.draftKey)
      : undefined,
    selectStep: setSelectedStepKey,
    updateStep,
    selectedStepReads:
      selectedStep?.type === "agent"
        ? describeStepReads(draftSteps, workflow.backendDefinition.stepsById, selectedStep.draftKey)
        : null,
    setStepReads,
    canMoveStep,
    moveStep,
    removeStep,
    addStep,
    canAddParallelAgent,
    addParallelAgent,
    changeStepAgent,
    removeParallelAgent,
    runAgentSeparately,
    // Types the installed framework cannot run stay listed (so a saved one shows) but say so.
    workflowTypeOptions: workflowTypes
      .filter((workflowType) => workflowType.available || workflowType.id === draftTypeId)
      .map((workflowType) => ({
        value: workflowType.id,
        label: workflowType.available ? workflowType.name : `${workflowType.name} (unavailable)`,
      })),
    draftTypeId,
    draftType,
    isConcurrent,
    isOrchestration,
    changeWorkflowType,
    orchestration: draftOrchestration,
    editOrchestration,
    setStepRouting,
    addBranch,
    updateBranch,
    removeBranch,
    isLoopBranch,
    validationWarnings,
    isDirty,
    discardChanges,
    validationIssues,
    issueStepKeys,
    isValidating,
    validate: () => void validate(),
    isDryRunning,
    dryRun: () => void dryRun(),
    isSaving,
    save: () => void save(),
  };
}
