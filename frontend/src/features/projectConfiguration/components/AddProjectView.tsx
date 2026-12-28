import type { FormEvent } from "react";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { FormField } from "../../../components/FormField";
import { Panel } from "../../../components/Panel";
import { SelectInput, type SelectOption } from "../../../components/SelectInput";
import { TextArea } from "../../../components/TextArea";
import { TextInput } from "../../../components/TextInput";
import { PageHeader, type BreadcrumbItem } from "../../../layouts/AppShell/PageHeader";
import {
  PROJECT_DESCRIPTION_MAX_LENGTH,
  PROJECT_NAME_MAX_LENGTH,
} from "../hooks/projectFormValidation";
import { useCreateProjectForm } from "../hooks/useCreateProjectForm";
import { useProjectUsers } from "../hooks/useProjectPeople";
import { INITIAL_STATUS_OPTIONS } from "../projectLabels";
import { PhaseRowsEditor } from "./PhaseRowsEditor";
import { SearchableSelect } from "../../../components/SearchableSelect";
import styles from "./AddProjectView.module.scss";

const FORM_ID = "add-project-form";
const NO_SELECTION_OPTION: SelectOption<string> = { value: "", label: "" };

interface AddProjectViewProps {
  /** Trail up to and including "Project Configuration". */
  parentBreadcrumbTrail: readonly BreadcrumbItem[];
}

export function AddProjectView({ parentBreadcrumbTrail }: AddProjectViewProps) {
  const form = useCreateProjectForm();
  const projectUsers = useProjectUsers();
  const { formValues, fieldErrors } = form;

  const domains = form.formOptions?.domains ?? [];
  const hasDomains = domains.length > 0;
  // The blank entry keeps the field empty until a domain is chosen.
  const domainOptions: SelectOption<string>[] = [
    NO_SELECTION_OPTION,
    ...domains.map((domain) => ({ value: domain.id, label: domain.name })),
  ];
  const tenantOptions: SelectOption<string>[] = (form.formOptions?.tenants ?? []).map((tenant) => ({
    value: tenant.id,
    label: tenant.name,
  }));

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    form.submit();
  }

  return (
    <>
      <PageHeader
        breadcrumbTrail={[...parentBreadcrumbTrail, "Add Project"]}
        title="Add Project"
        description="Define the project and, if you like, its phases. You can add members and configure workflows, agents, knowledge and integrations next."
      />

      <form id={FORM_ID} className={styles.form} onSubmit={handleSubmit} noValidate>
        <Panel title="Project Details" subtitle="Fields marked with * are required.">
          <div className={styles.fields}>
            <FormField label="Project Name" isRequired errorMessage={fieldErrors.name}>
              {(controlProps) => (
                <TextInput
                  {...controlProps}
                  placeholder="e.g. Claims Automation"
                  maxLength={PROJECT_NAME_MAX_LENGTH}
                  autoComplete="off"
                  value={formValues.name}
                  onChange={(event) => form.updateText("name", event.target.value)}
                />
              )}
            </FormField>
            <FormField
              label="Brief Description"
              helperText={`${formValues.description.length}/${PROJECT_DESCRIPTION_MAX_LENGTH} characters`}
              errorMessage={fieldErrors.description}
            >
              {(controlProps) => (
                <TextArea
                  {...controlProps}
                  rows={3}
                  placeholder="What does this project deliver and for whom?"
                  maxLength={PROJECT_DESCRIPTION_MAX_LENGTH}
                  value={formValues.description}
                  onChange={(event) => form.updateText("description", event.target.value)}
                />
              )}
            </FormField>
            <div className={styles.twoColumns}>
              <FormField
                label="Domain"
                isRequired={hasDomains}
                helperText={hasDomains ? undefined : "No domains have been set up yet."}
                errorMessage={fieldErrors.domainId}
              >
                {(controlProps) => (
                  <SelectInput
                    {...controlProps}
                    disabled={!hasDomains}
                    options={domainOptions}
                    value={formValues.domainId}
                    onValueChange={(domainId) => form.updateSelect("domainId", domainId)}
                  />
                )}
              </FormField>
              <FormField
                label="Tenant"
                isRequired={tenantOptions.length > 0}
                helperText={
                  tenantOptions.length === 0 ? "No tenants have been set up yet." : undefined
                }
                errorMessage={fieldErrors.tenantId}
              >
                {(controlProps) => (
                  <SelectInput
                    {...controlProps}
                    disabled={tenantOptions.length === 0}
                    options={tenantOptions}
                    value={formValues.tenantId}
                    onValueChange={(tenantId) => form.updateSelect("tenantId", tenantId)}
                  />
                )}
              </FormField>
              <FormField
                label="Project manager"
                helperText={
                  projectUsers.errorMessage
                    ? `Couldn't load users: ${projectUsers.errorMessage}`
                    : "Optional. Approved users, shown as Name (email)."
                }
              >
                {(controlProps) => (
                  <SearchableSelect
                    {...controlProps}
                    options={projectUsers.managerOptions}
                    value={formValues.projectManagerId}
                    placeholder="Search users"
                    emptyMessage={projectUsers.isLoading ? "Loading users…" : "No approved users."}
                    onValueChange={(userId) => form.updateSelect("projectManagerId", userId)}
                  />
                )}
              </FormField>
              <FormField label="Initial project status">
                {(controlProps) => (
                  <SelectInput
                    {...controlProps}
                    options={INITIAL_STATUS_OPTIONS}
                    value={formValues.status}
                    onValueChange={(status) => form.updateSelect("status", status)}
                  />
                )}
              </FormField>
            </div>
          </div>
        </Panel>

        <Panel
          title="Phases"
          subtitle="Optional. Each phase follows the one before it. You can add or change phases and dependencies later."
        >
          <PhaseRowsEditor
            phases={formValues.phases}
            errors={fieldErrors.phases}
            onChange={form.updatePhases}
          />
        </Panel>

        <div className={styles.footer}>
          <Button onClick={form.cancel} disabled={form.isSaving}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" leadingIcon="plus" isLoading={form.isSaving}>
            Create Project
          </Button>
        </div>
      </form>

      {form.isDiscardConfirmOpen && (
        <ConfirmDialog
          title="Discard this project?"
          message="The details you entered have not been saved."
          confirmLabel="Discard"
          cancelLabel="Cancel"
          closeLabel="Close"
          onConfirm={form.confirmDiscard}
          onCancel={form.keepEditing}
        />
      )}
    </>
  );
}
