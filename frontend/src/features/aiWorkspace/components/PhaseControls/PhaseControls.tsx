import type { WorkspacePhases } from "../../hooks/useWorkspacePhases";
import { joinClassNames } from "../../../../utils/joinClassNames";
import styles from "./PhaseControls.module.scss";

interface PhaseControlsProps {
  phases: WorkspacePhases;
  projectId: string | null;
  disabled: boolean;
}

const NO_ACCESS_HINT = "You don't hold a role of this phase.";

/**
 * In the top bar, beside the project switcher: every phase of the project. The ones this person is
 * let into can be chosen (choose again to go back to all of them); the others stay greyed out.
 * Nothing for a project without phases.
 */
export function PhaseControls({ phases, projectId, disabled }: PhaseControlsProps) {
  if (!projectId || phases.phases.length === 0) return null;

  return (
    <div className={styles.controls}>
      <ul className={styles.chips} aria-label="Project phases">
        {phases.phases.map((phase) => {
          const isSelected = phases.selected?.id === phase.id;
          return (
            <li key={phase.id}>
              <button
                type="button"
                className={joinClassNames(styles.chip, isSelected && styles.selected)}
                aria-pressed={isSelected}
                disabled={disabled || !phase.canAccess}
                title={phase.canAccess ? phase.description || undefined : NO_ACCESS_HINT}
                onClick={() => phases.select(isSelected ? "" : phase.id)}
              >
                {phase.name}
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
