import { FormField } from "../../../components/FormField";
import { MultiSelect } from "../../../components/MultiSelect";
import { usePhaseRoleOptions } from "../hooks/usePhaseRoleOptions";

interface PhaseRolesFieldProps {
  /** null: the project is still being created. */
  projectId: string | null;
  selectedIds: readonly string[];
  onChange: (roleIds: string[]) => void;
  label?: string;
  errorMessage?: string;
}

/** The project roles that see the workflows of a phase. The list comes from the backend, so new roles show up by themselves. */
export function PhaseRolesField({
  projectId,
  selectedIds,
  onChange,
  label = "Roles",
  errorMessage,
}: PhaseRolesFieldProps) {
  const { roles, isLoading, hasFailed } = usePhaseRoleOptions(projectId);
  const options = roles.map((role) => ({
    value: role.id,
    label: role.name,
    description: role.description || undefined,
  }));

  return (
    <FormField
      label={label}
      isRequired
      helperText="People holding one of these roles see the workflows of this phase, with what they produce. Administrators and a workflow's creator always do."
      errorMessage={hasFailed ? "Couldn't load roles. Close and try again." : errorMessage}
    >
      {(controlProps) => (
        <MultiSelect
          {...controlProps}
          options={options}
          values={selectedIds}
          onValuesChange={onChange}
          placeholder={isLoading ? "Loading roles…" : "Select roles"}
          emptyMessage={isLoading ? "Loading roles…" : "No roles available."}
        />
      )}
    </FormField>
  );
}
