import type { FormEvent } from "react";
import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { Modal } from "../../../components/Modal";
import { StatusMessage } from "../../../components/StatusMessage";
import { TextArea } from "../../../components/TextArea";
import { TextInput } from "../../../components/TextInput";
import { useRoleEditor } from "../hooks/useRoleEditor";
import type { Permission, Role } from "../types";
import { pluralize } from "../usersRolesLabels";
import { PermissionPicker } from "./PermissionPicker";
import styles from "./RoleEditorModal.module.scss";

const FORM_ID = "role-editor-form";

interface RoleEditorFormProps {
  existingRole: Role | null;
  catalogue: readonly Permission[];
  onClose: () => void;
}

function RoleEditorForm({ existingRole, catalogue, onClose }: RoleEditorFormProps) {
  const editor = useRoleEditor({ existingRole, catalogue, onSaved: onClose });
  const { formValues, fieldErrors } = editor;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void editor.submit();
  }

  return (
    <Modal
      size="lg"
      title={editor.isEditing ? "Edit role" : "Create role"}
      subtitle={
        editor.isEditing
          ? "Change the role's details and the permissions it grants."
          : "Name the role and choose the permissions it grants."
      }
      closeLabel="Close"
      onClose={onClose}
      footerStart={
        <Button variant="secondary" onClick={onClose} disabled={editor.isSaving}>
          Cancel
        </Button>
      }
      footerEnd={
        <Button type="submit" form={FORM_ID} variant="primary" isLoading={editor.isSaving}>
          {editor.isEditing ? "Save role" : "Create role"}
        </Button>
      }
    >
      <form id={FORM_ID} className={styles.form} onSubmit={handleSubmit} noValidate>
        <FormField label="Name" isRequired errorMessage={fieldErrors.name}>
          {(controlProps) => (
            <TextInput
              {...controlProps}
              autoComplete="off"
              value={formValues.name}
              onChange={(event) => editor.updateField("name", event.target.value)}
            />
          )}
        </FormField>
        <FormField label="Description" errorMessage={fieldErrors.description}>
          {(controlProps) => (
            <TextArea
              {...controlProps}
              value={formValues.description}
              onChange={(event) => editor.updateField("description", event.target.value)}
            />
          )}
        </FormField>

        <div className={styles.permissions}>
          <h3 className={styles.permissionsTitle}>Permissions</h3>
          {editor.unresolvedRefs.length > 0 && (
            <p className={styles.warning} role="note">
              {`${pluralize(editor.unresolvedRefs.length, "permission")} on this role (${editor.unresolvedRefs.join(", ")}) can't be matched to the permission catalogue and will be removed when you save.`}
            </p>
          )}
          <PermissionPicker
            catalogue={catalogue}
            selectedIds={formValues.permissionIds}
            disabled={editor.isSaving}
            errorMessage={fieldErrors.permissionIds}
            onChange={(permissionIds) => editor.updateField("permissionIds", permissionIds)}
          />
        </div>
      </form>
    </Modal>
  );
}

interface RoleEditorModalProps {
  /** `null` creates a role; a role edits it. */
  existingRole: Role | null;
  catalogue: readonly Permission[];
  isCatalogueLoading: boolean;
  catalogueError: string | null;
  onRetryCatalogue: () => void;
  onClose: () => void;
}

/** Waits for the permission catalogue (needed to show and save selections) before the form opens. */
export function RoleEditorModal({
  existingRole,
  catalogue,
  isCatalogueLoading,
  catalogueError,
  onRetryCatalogue,
  onClose,
}: RoleEditorModalProps) {
  if (isCatalogueLoading || catalogueError) {
    return (
      <Modal
        title={existingRole ? "Edit role" : "Create role"}
        closeLabel="Close"
        onClose={onClose}
      >
        {isCatalogueLoading ? (
          <StatusMessage tone="loading" message="Loading permissions…" />
        ) : (
          <StatusMessage
            tone="error"
            message={catalogueError ?? "Couldn't load permissions."}
            retryLabel="Try again"
            onRetry={onRetryCatalogue}
          />
        )}
      </Modal>
    );
  }
  return <RoleEditorForm existingRole={existingRole} catalogue={catalogue} onClose={onClose} />;
}
