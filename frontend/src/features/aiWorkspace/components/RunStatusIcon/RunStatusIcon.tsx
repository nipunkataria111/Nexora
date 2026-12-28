import { Icon, type IconName, type IconSize } from "../../../../components/Icon";
import { joinClassNames } from "../../../../utils/joinClassNames";
import type { RunStepStatus } from "../../runView/runViewTypes";
import styles from "./RunStatusIcon.module.scss";

/** Which Figma status glyph a step status uses. */
const STATUS_ICON: Record<RunStepStatus, IconName> = {
  queued: "status-queued",
  running: "status-running",
  needs_input: "status-needs-input",
  completed: "status-completed",
  failed: "status-needs-input",
  cancelled: "status-queued",
  interrupted: "status-needs-input",
};

interface RunStatusIconProps {
  status: RunStepStatus;
  size: IconSize;
}

/**
 * The status glyph of a step, coloured by its status. Decorative: the text beside it names the
 * status. A running step's arc turns.
 */
export function RunStatusIcon({ status, size }: RunStatusIconProps) {
  return (
    <Icon
      name={STATUS_ICON[status]}
      size={size}
      className={joinClassNames(styles.icon, styles[status])}
    />
  );
}
