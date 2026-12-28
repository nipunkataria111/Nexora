import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { TextInput } from "../../../components/TextInput";
import {
  createBlankPhase,
  movePhaseDraft,
  removePhaseDraft,
  updatePhaseDraft,
} from "../hooks/phaseDrafts";
import {
  PROJECT_DESCRIPTION_MAX_LENGTH,
  PROJECT_NAME_MAX_LENGTH,
} from "../hooks/projectFormValidation";
import type { PhaseDraft } from "../types";
import { PhaseRolesField } from "./PhaseRolesField";
import styles from "./PhaseRowsEditor.module.scss";

interface PhaseRowsEditorProps {
  phases: readonly PhaseDraft[];
  /** Per-row errors keyed by draft key. */
  errors?: Record<string, string>;
  onChange: (phases: PhaseDraft[]) => void;
}

/** The phases a new project starts with, first to last. */
export function PhaseRowsEditor({ phases, errors = {}, onChange }: PhaseRowsEditorProps) {
  return (
    <div className={styles.editor}>
      {phases.length > 0 && (
        <ol className={styles.rows} aria-label="Project phases">
          {phases.map((phase, index) => {
            const label = phase.name.trim() || `phase ${index + 1}`;
            return (
              <li key={phase.draftKey} className={styles.row}>
                <FormField label={`Phase ${index + 1} name`} errorMessage={errors[phase.draftKey]}>
                  {(controlProps) => (
                    <TextInput
                      {...controlProps}
                      maxLength={PROJECT_NAME_MAX_LENGTH}
                      autoComplete="off"
                      value={phase.name}
                      onChange={(event) =>
                        onChange(
                          updatePhaseDraft(phases, phase.draftKey, { name: event.target.value }),
                        )
                      }
                    />
                  )}
                </FormField>
                <FormField label={`Phase ${index + 1} description`}>
                  {(controlProps) => (
                    <TextInput
                      {...controlProps}
                      placeholder="Optional"
                      maxLength={PROJECT_DESCRIPTION_MAX_LENGTH}
                      autoComplete="off"
                      value={phase.description}
                      onChange={(event) =>
                        onChange(
                          updatePhaseDraft(phases, phase.draftKey, {
                            description: event.target.value,
                          }),
                        )
                      }
                    />
                  )}
                </FormField>
                <PhaseRolesField
                  projectId={null}
                  label={`Phase ${index + 1} roles`}
                  selectedIds={phase.roleIds}
                  onChange={(roleIds) =>
                    onChange(updatePhaseDraft(phases, phase.draftKey, { roleIds }))
                  }
                />
                <div className={styles.actions}>
                  <Button
                    size="sm"
                    aria-label={`Move ${label} up`}
                    disabled={index === 0}
                    onClick={() => onChange(movePhaseDraft(phases, phase.draftKey, -1))}
                  >
                    Up
                  </Button>
                  <Button
                    size="sm"
                    aria-label={`Move ${label} down`}
                    disabled={index === phases.length - 1}
                    onClick={() => onChange(movePhaseDraft(phases, phase.draftKey, 1))}
                  >
                    Down
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    leadingIcon="trash-danger"
                    aria-label={`Remove ${label}`}
                    onClick={() => onChange(removePhaseDraft(phases, phase.draftKey))}
                  >
                    Remove
                  </Button>
                </div>
              </li>
            );
          })}
        </ol>
      )}
      <div>
        <Button
          size="sm"
          leadingIcon="plus"
          onClick={() => onChange([...phases, createBlankPhase()])}
        >
          Add phase
        </Button>
      </div>
    </div>
  );
}
