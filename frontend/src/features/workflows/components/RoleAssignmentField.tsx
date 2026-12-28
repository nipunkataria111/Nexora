import { FormField } from "../../../components/FormField";
import { MultiSelect } from "../../../components/MultiSelect";
import { useWorkflowRoleOptions } from "../hooks/useWorkflowRoleOptions";

interface RoleAssignmentFieldProps {
  selectedIds: readonly string[];
  onChange: (roleIds: string[]) => void;
  isRequired?: boolean;
  helperText: string;
  errorMessage?: string;
}

/** The project roles a workflow is visible to. The list comes from the backend, so new roles show up by themselves. */
export function RoleAssignmentField({
  selectedIds,
  onChange,
  isRequired = false,
  helperText,
  errorMessage,
}: RoleAssignmentFieldProps) {
  const { roles, isLoading, hasFailed } = useWorkflowRoleOptions();
  const options = roles.map((role) => ({
    value: role.id,
    label: role.name,
    description: role.description || undefined,
  }));

  return (
    <FormField
      label="Assigned roles"
      isRequired={isRequired}
      helperText={helperText}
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
