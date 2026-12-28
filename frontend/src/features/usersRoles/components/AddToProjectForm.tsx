import { useState } from "react";
import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { SelectInput, type SelectOption } from "../../../components/SelectInput";
import type { ProjectSummary } from "../../projects/types";
import type { Role } from "../types";
import { RoleChecklist } from "./RoleChecklist";
import styles from "./UserAccessDrawer.module.scss";

const NO_PROJECT_SELECTED = "";

interface AddToProjectFormProps {
  /** Projects the user isn't in yet. */
  projects: readonly ProjectSummary[];
  roles: readonly Role[];
  isBusy: boolean;
  onAdd: (projectId: string, roleIds: string[]) => Promise<boolean>;
}

/** Adds the user to another project, optionally with an initial set of roles (needs `role.assign`; the drawer only shows it then). */
export function AddToProjectForm({ projects, roles, isBusy, onAdd }: AddToProjectFormProps) {
  const [projectId, setProjectId] = useState(NO_PROJECT_SELECTED);
  const [roleIds, setRoleIds] = useState<string[]>([]);

  if (projects.length === 0) {
    return <p className={styles.hint}>The user is in every project you can see.</p>;
  }

  const options: SelectOption<string>[] = [
    { value: NO_PROJECT_SELECTED, label: "Select a project" },
    ...projects.map((project) => ({ value: project.id, label: project.name || project.id })),
  ];

  async function handleAdd() {
    if (await onAdd(projectId, roleIds)) {
      setProjectId(NO_PROJECT_SELECTED);
      setRoleIds([]);
    }
  }

  return (
    <div className={styles.addForm}>
      <FormField label="Project">
        {(controlProps) => (
          <SelectInput
            {...controlProps}
            options={options}
            value={projectId}
            disabled={isBusy}
            onValueChange={setProjectId}
          />
        )}
      </FormField>
      <RoleChecklist
        legend="Initial roles"
        roles={roles}
        selectedRoleIds={roleIds}
        disabled={isBusy}
        emptyMessage="No roles exist yet. Create one on the Roles tab."
        onChange={setRoleIds}
      />
      <Button
        variant="primary"
        size="sm"
        leadingIcon="plus"
        disabled={isBusy || projectId === NO_PROJECT_SELECTED}
        onClick={() => void handleAdd()}
      >
        Add to project
      </Button>
    </div>
  );
}
