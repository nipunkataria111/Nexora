import { useState, type FormEvent } from "react";
import { Button } from "../../../components/Button";
import { DefinitionList } from "../../../components/DefinitionList";
import { FormField } from "../../../components/FormField";
import { MultiSelect } from "../../../components/MultiSelect";
import { SelectInput } from "../../../components/SelectInput";
import { TextArea } from "../../../components/TextArea";
import { TextInput } from "../../../components/TextInput";
import {
  PROJECT_DESCRIPTION_MAX_LENGTH,
  PROJECT_NAME_MAX_LENGTH,
} from "../hooks/projectFormValidation";
import type { PhaseChanges, PlanPhase } from "../types";
import { PhaseRolesField } from "./PhaseRolesField";
import { PhaseWorkflows, type WorkflowChoice } from "./PhaseWorkflows";
import styles from "./PhaseDetails.module.scss";

const FOLLOWS_PREVIOUS = "previous";
const OWN_LIST = "chosen";

interface PhaseDetailsProps {
  projectId: string;
  phase: PlanPhase;
  /** The whole plan, in order: names the dependencies and offers the earlier phases as choices. */
  phases: readonly PlanPhase[];
  /** The project's workflows, the choices for this phase. */
  workflows: readonly WorkflowChoice[];
  onSetWorkflows: (workflowIds: string[]) => void;
  isEditable: boolean;
  isSaving: boolean;
  onSave: (changes: PhaseChanges) => Promise<boolean>;
  onMove: (toIndex: number) => void;
  onDelete: () => void;
  onClose: () => void;
}

/** One phase: what it is, what it waits for, and everything that can be done with it. */
export function PhaseDetails({
  projectId,
  phase,
  phases,
  workflows,
  onSetWorkflows,
  isEditable,
  isSaving,
  onSave,
  onMove,
  onDelete,
  onClose,
}: PhaseDetailsProps) {
  const [isEditing, setIsEditing] = useState(false);
  const [name, setName] = useState(phase.name);
  const [description, setDescription] = useState(phase.description);
  const [mode, setMode] = useState(phase.followsPrevious ? FOLLOWS_PREVIOUS : OWN_LIST);
  const [dependsOn, setDependsOn] = useState<string[]>(phase.dependsOn);
  const [roleIds, setRoleIds] = useState<string[]>(phase.roles.map((role) => role.id));
  const [nameError, setNameError] = useState<string>();
  const [rolesError, setRolesError] = useState<string>();

  const index = phases.findIndex((candidate) => candidate.id === phase.id);
  const earlier = phases.slice(0, index);
  const dependencyNames = phases
    .filter((candidate) => phase.dependsOn.includes(candidate.id))
    .map((candidate) => candidate.name);

  function startEditing() {
    setName(phase.name);
    setDescription(phase.description);
    setMode(phase.followsPrevious ? FOLLOWS_PREVIOUS : OWN_LIST);
    setDependsOn(phase.dependsOn);
    setRoleIds(phase.roles.map((role) => role.id));
    setNameError(undefined);
    setRolesError(undefined);
    setIsEditing(true);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim()) {
      setNameError("Enter a phase name.");
      return;
    }
    if (roleIds.length === 0) {
      setRolesError("Choose at least one role.");
      return;
    }
    const followsPrevious = mode === FOLLOWS_PREVIOUS;
    const saved = await onSave({
      name: name.trim(),
      description: description.trim(),
      roleIds,
      followsPrevious,
      ...(followsPrevious ? {} : { dependsOn }),
    });
    if (saved) setIsEditing(false);
  }

  return (
    <aside className={styles.details} aria-label={`Phase ${phase.name}`}>
      <header className={styles.header}>
        <h3 className={styles.title}>{phase.name}</h3>
        <Button size="sm" variant="ghost" className={styles.close} onClick={onClose}>
          Close
        </Button>
      </header>

      {isEditing && isEditable ? (
        <form className={styles.form} onSubmit={(event) => void submit(event)} noValidate>
          <FormField label="Phase name" isRequired errorMessage={nameError}>
            {(controlProps) => (
              <TextInput
                {...controlProps}
                maxLength={PROJECT_NAME_MAX_LENGTH}
                value={name}
                onChange={(event) => {
                  setName(event.target.value);
                  setNameError(undefined);
                }}
              />
            )}
          </FormField>
          <FormField label="Description">
            {(controlProps) => (
              <TextArea
                {...controlProps}
                rows={3}
                maxLength={PROJECT_DESCRIPTION_MAX_LENGTH}
                value={description}
                onChange={(event) => setDescription(event.target.value)}
              />
            )}
          </FormField>
          <PhaseRolesField
            projectId={projectId}
            selectedIds={roleIds}
            errorMessage={rolesError}
            onChange={(selected) => {
              setRoleIds(selected);
              setRolesError(undefined);
            }}
          />
          <FormField label="Follows">
            {(controlProps) => (
              <SelectInput
                {...controlProps}
                options={[
                  { value: FOLLOWS_PREVIOUS, label: "The phase before it" },
                  { value: OWN_LIST, label: "Phases I choose" },
                ]}
                value={mode}
                onValueChange={setMode}
              />
            )}
          </FormField>
          {mode === OWN_LIST && (
            <FormField
              label="Follows these phases"
              helperText="Only earlier phases can be chosen. With none, it follows nothing."
            >
              {(controlProps) => (
                <MultiSelect
                  {...controlProps}
                  options={earlier.map((candidate) => ({
                    value: candidate.id,
                    label: candidate.name,
                  }))}
                  values={dependsOn.filter((id) =>
                    earlier.some((candidate) => candidate.id === id),
                  )}
                  emptyMessage="This is the first phase."
                  onValuesChange={setDependsOn}
                />
              )}
            </FormField>
          )}
          <div className={styles.actions}>
            <Button size="sm" onClick={() => setIsEditing(false)} disabled={isSaving}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" type="submit" isLoading={isSaving}>
              Save
            </Button>
          </div>
        </form>
      ) : (
        <>
          <DefinitionList
            columns={2}
            items={[
              { term: "Description", description: phase.description || "No description." },
              {
                term: "Roles",
                description: phase.roleRestricted
                  ? phase.roles.map((role) => role.name).join(", ")
                  : "No roles yet: its workflows are open to everyone who may read them.",
              },
              {
                term: "Follows",
                description: dependencyNames.join(", ") || "Nothing: it is the first",
              },
            ]}
          />
          <PhaseWorkflows
            phase={phase}
            choices={workflows}
            isEditable={isEditable}
            isSaving={isSaving}
            onChange={onSetWorkflows}
          />
          {isEditable && (
            <div className={styles.actions}>
              <Button size="sm" leadingIcon="pencil" disabled={isSaving} onClick={startEditing}>
                Edit
              </Button>
              <Button
                size="sm"
                leadingIcon="arrow-left"
                disabled={isSaving || index === 0}
                onClick={() => onMove(index - 1)}
              >
                Move earlier
              </Button>
              <Button
                size="sm"
                leadingIcon="arrow-right"
                disabled={isSaving || index === phases.length - 1}
                onClick={() => onMove(index + 1)}
              >
                Move later
              </Button>
              {phase.canDelete && (
                <Button
                  size="sm"
                  variant="danger"
                  leadingIcon="trash-danger"
                  disabled={isSaving}
                  onClick={onDelete}
                >
                  Delete phase
                </Button>
              )}
            </div>
          )}
        </>
      )}
    </aside>
  );
}
