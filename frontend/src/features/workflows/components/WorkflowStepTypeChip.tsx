import { Icon } from "../../../components/Icon";
import { joinClassNames } from "../../../utils/joinClassNames";
import type { WorkflowStepType } from "../types";
import { WORKFLOW_STEP_TYPE_DISPLAY } from "../workflowLabels";
import styles from "./WorkflowStepTypeChip.module.scss";

interface WorkflowStepTypeChipProps {
  stepType: WorkflowStepType;
}

/** Coloured icon + label for a step type, used on step cards and in the builder legend. */
export function WorkflowStepTypeChip({ stepType }: WorkflowStepTypeChipProps) {
  const typeDisplay = WORKFLOW_STEP_TYPE_DISPLAY[stepType];
  return (
    <span className={joinClassNames(styles.chip, styles[stepType])}>
      <Icon name={typeDisplay.icon} size="2xs" />
      {typeDisplay.label}
    </span>
  );
}
