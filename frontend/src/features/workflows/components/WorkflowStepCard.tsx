import { Badge } from "../../../components/Badge";
import { joinClassNames } from "../../../utils/joinClassNames";
import type { WorkflowStepDraft, WorkflowStepRunState } from "../types";
import { STEP_RUN_STATE_DISPLAY } from "../workflowLabels";
import styles from "./WorkflowStepCard.module.scss";
import { WorkflowStepTypeChip } from "./WorkflowStepTypeChip";

interface WorkflowStepCardProps {
  step: WorkflowStepDraft;
  runState: WorkflowStepRunState;
  hasIssue: boolean;
  /** Shown instead of the step's name, e.g. one agent of a parallel step. */
  titleLabel?: string;
  /** Shown instead of the stored performer id, e.g. the agent's name. */
  performerLabel?: string;
  /** Edit mode: the card becomes a toggle button that selects the step. */
  isSelectable: boolean;
  isSelected: boolean;
  onSelect: () => void;
}

/** One node on the builder canvas: type chip, title, performer and run state (Figma 169:2603). */
export function WorkflowStepCard({
  step,
  runState,
  hasIssue,
  titleLabel,
  performerLabel,
  isSelectable,
  isSelected,
  onSelect,
}: WorkflowStepCardProps) {
  const runStateDisplay = STEP_RUN_STATE_DISPLAY[runState];
  const cardClassName = joinClassNames(
    styles.card,
    styles[`type-${step.type}`],
    isSelectable && styles.selectable,
    isSelected && styles.selected,
    hasIssue && styles.hasIssue,
    runState === "running" && styles.running,
  );

  const content = (
    <>
      <span className={styles.accent} aria-hidden="true" />
      <WorkflowStepTypeChip stepType={step.type} />
      <span className={styles.title}>{titleLabel || step.title || "Untitled step"}</span>
      <span className={styles.subtitle}>{performerLabel || step.subtitle || "—"}</span>
      <span className={styles.runState}>
        <Badge tone={runStateDisplay.tone} icon={runStateDisplay.icon}>
          {runStateDisplay.label}
        </Badge>
      </span>
    </>
  );

  return isSelectable ? (
    <button type="button" className={cardClassName} aria-pressed={isSelected} onClick={onSelect}>
      {content}
    </button>
  ) : (
    <div className={cardClassName}>{content}</div>
  );
}
