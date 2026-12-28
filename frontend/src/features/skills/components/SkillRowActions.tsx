import { useNavigate } from "react-router";
import { IconButton } from "../../../components/IconButton";
import { buildSkillDetailPath, buildSkillEditorPath } from "../skillRoutes";
import { describeStatusToggle } from "../skillLabels";
import type { SkillSummary } from "../types";
import styles from "./SkillRowActions.module.scss";

interface SkillRowActionsProps {
  skill: SkillSummary;
  isBusy: boolean;
  onDuplicate: (skill: SkillSummary) => void;
  onToggleStatus: (skill: SkillSummary) => void;
  onDelete: (skill: SkillSummary) => void;
}

/** View · Edit · Duplicate · Activate/Deactivate · Delete (Figma 40:11324 actions column). */
export function SkillRowActions({
  skill,
  isBusy,
  onDuplicate,
  onToggleStatus,
  onDelete,
}: SkillRowActionsProps) {
  const navigate = useNavigate();

  return (
    <div className={styles.actions}>
      <IconButton
        icon="eye"
        iconSize="md-plus"
        variant="compact"
        label={`View ${skill.name}`}
        onClick={() => navigate(buildSkillDetailPath(skill.id))}
      />
      <IconButton
        icon="pencil"
        iconSize="md-plus"
        variant="compact"
        label={`Edit ${skill.name}`}
        onClick={() => navigate(buildSkillEditorPath(skill.id))}
      />
      <IconButton
        icon="copy"
        iconSize="md-plus"
        variant="compact"
        label={`Duplicate ${skill.name}`}
        disabled={isBusy}
        onClick={() => onDuplicate(skill)}
      />
      <IconButton
        icon="power"
        iconSize="md-plus"
        variant="compact"
        label={`${describeStatusToggle(skill.status)} ${skill.name}`}
        disabled={isBusy}
        onClick={() => onToggleStatus(skill)}
      />
      <IconButton
        icon="trash-danger"
        iconSize="md-plus"
        variant="compact"
        label={`Delete ${skill.name}`}
        className={styles.deleteAction}
        disabled={isBusy}
        onClick={() => onDelete(skill)}
      />
    </div>
  );
}
