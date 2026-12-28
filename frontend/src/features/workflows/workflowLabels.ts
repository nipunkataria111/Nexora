import type { BadgeTone } from "../../components/Badge";
import type { IconName } from "../../components/Icon";
import type { SelectOption } from "../../components/SelectInput";
import { OUTPUT_VARIABLE_MAX_LENGTH } from "./outputVariableRules";
import type {
  WorkflowRunState,
  WorkflowStatus,
  WorkflowStepRunState,
  WorkflowStepType,
} from "./types";

export const WORKFLOW_STATUS_DISPLAY: Record<WorkflowStatus, { label: string; tone: BadgeTone }> = {
  active: { label: "Active", tone: "success" },
  inactive: { label: "Inactive", tone: "neutral" },
};

export const WORKFLOW_STATUS_OPTIONS: readonly SelectOption<WorkflowStatus>[] = [
  { value: "active", label: "Active" },
  { value: "inactive", label: "Inactive" },
];

export const ALL_STATUSES_FILTER_VALUE = "all";

export const STATUS_FILTER_OPTIONS: readonly SelectOption<string>[] = [
  { value: ALL_STATUSES_FILTER_VALUE, label: "Status: All" },
  ...WORKFLOW_STATUS_OPTIONS,
];

export const WORKFLOW_TOKENS_LABELS = {
  label: "Workflow Tokens",
  helperText: "The token limit for this workflow.",
  invalidError: "Enter a positive whole number of tokens, without commas.",
};

/** Step types in legend order (Figma 169:2559). `isFixed` steps can't be moved or removed. */
export const WORKFLOW_STEP_TYPE_DISPLAY: Record<
  WorkflowStepType,
  { label: string; icon: IconName; isFixed: boolean }
> = {
  trigger: { label: "Trigger", icon: "node-trigger", isFixed: true },
  agent: { label: "Agent", icon: "node-agent", isFixed: false },
  tool: { label: "Tool / Skill", icon: "node-tool", isFixed: false },
  approval: { label: "Approval", icon: "node-approval", isFixed: false },
  condition: { label: "Condition", icon: "node-condition", isFixed: false },
  integration: { label: "Integration action", icon: "node-integration", isFixed: false },
  // An orchestration workflow's team of agents (Group Chat, Handoff…): edited as a whole.
  orchestration: { label: "Agent team", icon: "node-agent", isFixed: true },
  end: { label: "End", icon: "node-end", isFixed: true },
};

/** Types a user can add between Trigger and End. */
export const ADDABLE_STEP_TYPE_OPTIONS: readonly SelectOption<WorkflowStepType>[] = (
  ["agent", "tool", "approval", "condition", "integration", "end"] as const
).map((stepType) => ({ value: stepType, label: WORKFLOW_STEP_TYPE_DISPLAY[stepType].label }));

export const STEP_RUN_STATE_DISPLAY: Record<
  WorkflowStepRunState,
  { label: string; icon: IconName; tone: BadgeTone }
> = {
  pending: { label: "Pending", icon: "clock", tone: "neutral" },
  running: { label: "Running", icon: "loader", tone: "neutral" },
  completed: { label: "Completed", icon: "check", tone: "neutral" },
  approval_required: { label: "Approval Required", icon: "user-check", tone: "neutral" },
  failed: { label: "Failed", icon: "close", tone: "danger" },
};

export const RUN_STATE_DISPLAY: Record<
  WorkflowRunState,
  { label: string; icon: IconName; tone: BadgeTone }
> = {
  idle: { label: "Not run yet", icon: "clock", tone: "neutral" },
  running: { label: "Running", icon: "loader", tone: "neutral" },
  completed: { label: "Completed", icon: "check", tone: "neutral" },
  failed: { label: "Failed", icon: "close", tone: "danger" },
};

/** Step types whose reply is stored in a workflow variable (the backend's `writes`). */
const OUTPUT_VARIABLE_STEP_TYPES: readonly WorkflowStepType[] = ["agent", "tool"];

export function canEditOutputVariable(stepType: WorkflowStepType): boolean {
  return OUTPUT_VARIABLE_STEP_TYPES.includes(stepType);
}

export const OUTPUT_VARIABLE_LABELS = {
  label: "Output variable",
  helperText:
    "The workflow variable that receives this step's reply; the next step reads it. Leave blank to name it after the step.",
  tooLongError: `Keep the output variable to ${OUTPUT_VARIABLE_MAX_LENGTH} characters or fewer.`,
  invalidCharactersError:
    "Start with a letter or underscore, then use only letters, numbers or underscores.",
  fixBeforeSaveError: "Fix the output variable before saving.",
};

/** Step types whose "Performed by" maps to a backend field (`agentId` / `toolId`). */
const PERFORMER_FIELD_HELP: Partial<Record<WorkflowStepType, string>> = {
  agent: "The project agent that runs this step.",
  tool: "Id of the tool this step calls.",
  integration: "Id of the tool this step calls.",
};

export function canEditPerformer(stepType: WorkflowStepType): boolean {
  return stepType in PERFORMER_FIELD_HELP;
}

/** Other step types have no performer field on the backend yet. */
export function describePerformerField(stepType: WorkflowStepType): string {
  return PERFORMER_FIELD_HELP[stepType] ?? "Not available yet for this step type.";
}
