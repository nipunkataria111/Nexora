import { useState } from "react";
import { readUserIdFromAddress } from "../../../api/backendLimits";
import { Badge } from "../../../components/Badge";
import { DataTable, type DataTableColumn } from "../../../components/DataTable";
import { FormField } from "../../../components/FormField";
import { SelectInput, type SelectOption } from "../../../components/SelectInput";
import { TextInput } from "../../../components/TextInput";
import { EMPTY_VALUE, getInitials } from "../../../utils/formatters";
import {
  createBlankMember,
  toMemberDrafts,
  updateMemberDraft,
  removeMemberDraft,
} from "../hooks/memberDrafts";
import {
  PROJECT_DESCRIPTION_MAX_LENGTH,
  PROJECT_NAME_MAX_LENGTH,
  validateMemberDrafts,
} from "../hooks/projectFormValidation";
import { UNASSIGNED_MANAGER_VALUE } from "../projectLabels";
import { CONFIGURE_SECTIONS, EDITABLE_CONFIGURE_SECTIONS } from "../projectRoutes";
import type { NamedOption, ProjectMember } from "../types";
import { ConfigureSectionPanel, type ConfigureSectionProps } from "./ConfigureSectionPanel";
import { MemberRowsEditor } from "./MemberRowsEditor";
import styles from "./ProjectProfileSections.module.scss";
import { TextArea } from "../../../components/TextArea";
import { useFunctionalRoles, useProjectUsers } from "../hooks/useProjectPeople";
import { SearchableSelect } from "../../../components/SearchableSelect";

function sectionCopy(sectionId: (typeof CONFIGURE_SECTIONS)[number]["id"]) {
  const section = CONFIGURE_SECTIONS.find((candidate) => candidate.id === sectionId);
  return {
    title: section?.label ?? "",
    description: section?.description ?? "",
    isEditable: EDITABLE_CONFIGURE_SECTIONS.has(sectionId),
  };
}

// ---------- Details ----------

export function DetailsSection(sectionProps: ConfigureSectionProps) {
  const { project, isEditing } = sectionProps;
  const [name, setName] = useState(project.name);
  const [description, setDescription] = useState(project.description);
  const [nameError, setNameError] = useState<string>();

  function startEditing() {
    setName(project.name);
    setDescription(project.description);
    setNameError(undefined);
    sectionProps.onStartEditing();
  }

  function submit() {
    if (!name.trim()) {
      setNameError("Enter a project name.");
      return;
    }
    void sectionProps.onSave({ section: "details", name, description });
  }

  return (
    <ConfigureSectionPanel
      {...sectionCopy("details")}
      canEdit={sectionProps.canEdit}
      isEditing={isEditing}
      isSaving={sectionProps.isSaving}
      onStartEditing={startEditing}
      onCancel={sectionProps.onCancel}
      onSubmit={submit}
    >
      {isEditing ? (
        <div className={styles.editFields}>
          <FormField label="Project name" isRequired errorMessage={nameError}>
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
          <FormField
            label="Description"
            helperText={`${description.length}/${PROJECT_DESCRIPTION_MAX_LENGTH} characters`}
          >
            {(controlProps) => (
              <TextArea
                {...controlProps}
                rows={4}
                maxLength={PROJECT_DESCRIPTION_MAX_LENGTH}
                value={description}
                onChange={(event) => setDescription(event.target.value)}
              />
            )}
          </FormField>
        </div>
      ) : (
        <dl className={styles.facts}>
          <div>
            <dt className={styles.factTerm}>Project name</dt>
            <dd className={styles.factValue}>{project.name}</dd>
          </div>
          <div>
            <dt className={styles.factTerm}>Description</dt>
            <dd className={styles.factValueSecondary}>
              {project.description || "No description provided."}
            </dd>
          </div>
        </dl>
      )}
    </ConfigureSectionPanel>
  );
}

// ---------- Domain & PM ----------

interface DomainSectionProps extends ConfigureSectionProps {
  domains: readonly NamedOption[];
}

export function DomainSection({ domains, ...sectionProps }: DomainSectionProps) {
  const { project, isEditing } = sectionProps;
  const [domainId, setDomainId] = useState(project.domainId);
  const [managerId, setManagerId] = useState(project.projectManagerId ?? UNASSIGNED_MANAGER_VALUE);
  // The project response names the manager but has no e-mail: take it from the project's members,
  // else from the approved users (fetched once for the session, as for editing).
  const managerMember = project.members.find(
    (member) => member.userId === project.projectManagerId,
  );
  const needsManagerEmail = Boolean(project.projectManagerId) && !managerMember;
  const projectUsers = useProjectUsers(isEditing || needsManagerEmail);
  const managerAddress =
    managerMember?.email ??
    projectUsers.users.find((user) => user.subject === project.projectManagerId)?.email ??
    "";
  // A user without an e-mail is addressed by an id-based placeholder: not worth showing.
  const managerEmail = readUserIdFromAddress(managerAddress) ? "" : managerAddress;

  const domainOptions: SelectOption<string>[] = domains.map((domain) => ({
    value: domain.id,
    label: domain.name,
  }));
  // The current manager stays selectable even if they're no longer an approved user.
  const isManagerListed = projectUsers.managerOptions.some(
    (option) => option.value === project.projectManagerId,
  );
  const managerOptions = [
    { value: UNASSIGNED_MANAGER_VALUE, label: "Unassigned" },
    ...(project.projectManagerId && !isManagerListed
      ? [
          {
            value: project.projectManagerId,
            label: project.projectManagerName ?? project.projectManagerId,
          },
        ]
      : []),
    ...projectUsers.managerOptions,
  ];

  function startEditing() {
    setDomainId(project.domainId);
    setManagerId(project.projectManagerId ?? UNASSIGNED_MANAGER_VALUE);
    sectionProps.onStartEditing();
  }

  return (
    <ConfigureSectionPanel
      {...sectionCopy("domain")}
      canEdit={sectionProps.canEdit}
      isEditing={isEditing}
      isSaving={sectionProps.isSaving}
      onStartEditing={startEditing}
      onCancel={sectionProps.onCancel}
      onSubmit={() =>
        void sectionProps.onSave({
          section: "domain",
          domainId,
          projectManagerId: managerId || null,
        })
      }
    >
      {isEditing ? (
        <div className={styles.editTwoColumns}>
          <FormField
            label="Domain"
            isRequired={domains.length > 0}
            helperText={domains.length > 0 ? undefined : "No domains have been set up yet."}
          >
            {(controlProps) => (
              <SelectInput
                {...controlProps}
                disabled={domains.length === 0}
                options={domainOptions}
                value={domainId}
                onValueChange={setDomainId}
              />
            )}
          </FormField>
          <FormField
            label="Project manager"
            helperText={
              projectUsers.errorMessage
                ? `Couldn't load users: ${projectUsers.errorMessage}`
                : "Approved users, shown as Name (email)."
            }
          >
            {(controlProps) => (
              <SearchableSelect
                {...controlProps}
                options={managerOptions}
                value={managerId}
                placeholder="Search users"
                emptyMessage={projectUsers.isLoading ? "Loading users…" : "No approved users."}
                onValueChange={setManagerId}
              />
            )}
          </FormField>
        </div>
      ) : (
        <dl className={styles.factColumns}>
          <div>
            <dt className={styles.factTerm}>Domain</dt>
            <dd className={styles.factValue}>{project.domainName || "—"}</dd>
          </div>
          <div>
            <dt className={styles.factTerm}>Project manager</dt>
            <dd className={styles.factValueWithDetail}>
              <span className={styles.factValue}>{project.projectManagerName ?? "Unassigned"}</span>
              {managerEmail && <span className={styles.factDetail}>{managerEmail}</span>}
            </dd>
          </div>
        </dl>
      )}
    </ConfigureSectionPanel>
  );
}

// ---------- Members & functional roles ----------

const MEMBER_COLUMNS: DataTableColumn<ProjectMember>[] = [
  {
    id: "member",
    header: "Member",
    renderCell: (member) => (
      <span className={styles.memberCell}>
        <span className={styles.avatar} aria-hidden="true">
          {getInitials(member.name)}
        </span>
        <span className={styles.memberText}>
          <span className={styles.memberName}>{member.name}</span>
          <span className={styles.memberEmail}>{member.email}</span>
        </span>
      </span>
    ),
  },
  {
    id: "role",
    header: "Functional role",
    className: styles.roleColumn,
    renderCell: (member) =>
      member.role ? <Badge tone="neutral">{member.role}</Badge> : EMPTY_VALUE,
  },
];

export function MembersSection(sectionProps: ConfigureSectionProps) {
  const { project, isEditing } = sectionProps;
  const [memberDrafts, setMemberDrafts] = useState(() => toMemberDrafts(project.members));
  const [memberErrors, setMemberErrors] = useState<Record<string, string>>({});
  // Roles are only fetched once the section is edited (and then cached for the session).
  const functionalRoles = useFunctionalRoles(isEditing);
  // Members are picked from the approved users, like the project manager.
  const projectUsers = useProjectUsers(isEditing);

  function startEditing() {
    setMemberDrafts(toMemberDrafts(project.members));
    setMemberErrors({});
    sectionProps.onStartEditing();
  }

  function submit() {
    const validationErrors = validateMemberDrafts(memberDrafts);
    setMemberErrors(validationErrors);
    if (Object.keys(validationErrors).length > 0) return;
    void sectionProps.onSave({
      section: "members",
      members: memberDrafts
        .filter((member) => member.email.trim())
        .map((member) => ({ email: member.email.trim().toLowerCase(), role: member.role })),
    });
  }

  return (
    <ConfigureSectionPanel
      {...sectionCopy("members")}
      canEdit={sectionProps.canEdit}
      isEditing={isEditing}
      isSaving={sectionProps.isSaving}
      onStartEditing={startEditing}
      onCancel={sectionProps.onCancel}
      onSubmit={submit}
    >
      {isEditing ? (
        <MemberRowsEditor
          members={memberDrafts}
          errors={memberErrors}
          existingDraftKeys={new Set(project.members.map((member) => member.id))}
          roleOptions={functionalRoles.roleOptions}
          isLoadingRoles={functionalRoles.isLoading}
          rolesErrorMessage={functionalRoles.errorMessage}
          userOptions={projectUsers.userOptions}
          isLoadingUsers={projectUsers.isLoading}
          usersErrorMessage={projectUsers.errorMessage}
          onChange={(draftKey, changes) => {
            setMemberDrafts((currentDrafts) => updateMemberDraft(currentDrafts, draftKey, changes));
            setMemberErrors({});
          }}
          onRemove={(draftKey) =>
            setMemberDrafts((currentDrafts) => removeMemberDraft(currentDrafts, draftKey))
          }
          onAdd={() => setMemberDrafts((currentDrafts) => [...currentDrafts, createBlankMember()])}
        />
      ) : (
        <DataTable
          caption="Project members"
          columns={MEMBER_COLUMNS}
          rows={project.members}
          getRowKey={(member) => member.id}
          isLoading={false}
          loadingMessage=""
          emptyMessage="No members yet. Use Edit to add people and their roles."
        />
      )}
    </ConfigureSectionPanel>
  );
}
