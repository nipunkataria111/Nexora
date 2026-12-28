import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { SelectInput } from "../../../components/SelectInput";
import { SearchableSelect } from "../../../components/SearchableSelect";
import type { FunctionalRole, MemberDraft } from "../types";
import styles from "./MemberRowsEditor.module.scss";

interface MemberRowsEditorProps {
  members: readonly MemberDraft[];
  /** Per-row errors keyed by draft key. */
  errors?: Record<string, string>;
  onChange: (draftKey: string, changes: { email?: string; role?: FunctionalRole }) => void;
  onRemove: (draftKey: string) => void;
  onAdd: () => void;
  /** Rows that are already members: their person is fixed, but their role can change and they can be removed. */
  existingDraftKeys?: ReadonlySet<string>;
  /** Functional role names from the backend (`GET /admin/roles`). */
  roleOptions: ReadonlyArray<{ value: string; label: string }>;
  isLoadingRoles?: boolean;
  /** Shown under the role field when roles couldn't be loaded. */
  rolesErrorMessage?: string | null;
  /** Approved users (`GET /admin/users`): value is the lower-cased email, label "Name (email)". */
  userOptions: ReadonlyArray<{ value: string; label: string }>;
  isLoadingUsers?: boolean;
  /** Shown under the email field when users couldn't be loaded. */
  usersErrorMessage?: string | null;
}

/** The approved users a row can pick: not ones other rows already use, plus its own email. */
function buildEmailOptions(
  member: MemberDraft,
  members: readonly MemberDraft[],
  userOptions: MemberRowsEditorProps["userOptions"],
) {
  const ownEmail = member.email.trim().toLowerCase();
  const takenEmails = new Set(
    members
      .filter((candidate) => candidate.draftKey !== member.draftKey)
      .map((candidate) => candidate.email.trim().toLowerCase()),
  );
  const availableOptions = userOptions.filter((option) => !takenEmails.has(option.value));
  // An existing row keeps its email even if that person is no longer an approved user.
  return ownEmail && !availableOptions.some((option) => option.value === ownEmail)
    ? [{ value: ownEmail, label: member.email }, ...availableOptions]
    : availableOptions;
}

/**
 * A row's role choices: a placeholder until one is picked, and the row's own role even if the
 * backend no longer lists it (an existing row keeps it).
 */
function buildRoleOptions(
  member: MemberDraft,
  roleOptions: MemberRowsEditorProps["roleOptions"],
  isLoadingRoles: boolean,
) {
  if (!member.role) {
    if (isLoadingRoles) return [{ value: "", label: "Loading roles…" }];
    if (roleOptions.length === 0) return [{ value: "", label: "No roles available" }];
    return [{ value: "", label: "Select a role" }, ...roleOptions];
  }
  return roleOptions.some((option) => option.value === member.role)
    ? roleOptions
    : [{ value: member.role, label: member.role }, ...roleOptions];
}

/** Why a row can't pick a role yet, if it can't. */
function describeRolesProblem(
  rolesErrorMessage: string | null,
  isLoadingRoles: boolean,
  roleCount: number,
) {
  if (rolesErrorMessage) return `Couldn't load roles: ${rolesErrorMessage}`;
  if (!isLoadingRoles && roleCount === 0) return "No functional roles are set up yet.";
  return undefined;
}

/** Email + functional role rows with Remove, plus Add member (Figma 170:7191 / 170:9324). */
export function MemberRowsEditor({
  members,
  errors = {},
  onChange,
  onRemove,
  onAdd,
  existingDraftKeys = new Set<string>(),
  roleOptions,
  isLoadingRoles = false,
  rolesErrorMessage = null,
  userOptions,
  isLoadingUsers = false,
  usersErrorMessage = null,
}: MemberRowsEditorProps) {
  const rolesProblem = describeRolesProblem(rolesErrorMessage, isLoadingRoles, roleOptions.length);
  const canPickRole = !isLoadingRoles && roleOptions.length > 0;
  return (
    <div className={styles.editor}>
      {members.length > 0 && (
        <ul className={styles.rows} aria-label="Project members">
          {members.map((member) => {
            const isExisting = existingDraftKeys.has(member.draftKey);
            return (
              <li key={member.draftKey} className={styles.row}>
                <FormField
                  label="Email address"
                  errorMessage={errors[member.draftKey]}
                  helperText={
                    !isExisting && usersErrorMessage
                      ? `Couldn't load users: ${usersErrorMessage}`
                      : undefined
                  }
                >
                  {(controlProps) => (
                    <SearchableSelect
                      {...controlProps}
                      options={buildEmailOptions(member, members, userOptions)}
                      value={member.email.trim().toLowerCase()}
                      placeholder="Search users"
                      emptyMessage={isLoadingUsers ? "Loading users…" : "No approved users."}
                      disabled={isExisting}
                      onValueChange={(email) => onChange(member.draftKey, { email })}
                    />
                  )}
                </FormField>
                <FormField label="Functional project role" helperText={rolesProblem}>
                  {(controlProps) => (
                    <SelectInput
                      {...controlProps}
                      options={buildRoleOptions(member, roleOptions, isLoadingRoles)}
                      disabled={!canPickRole}
                      value={member.role}
                      onValueChange={(role) => onChange(member.draftKey, { role })}
                    />
                  )}
                </FormField>
                <Button
                  size="sm"
                  variant="danger"
                  leadingIcon="trash-danger"
                  className={styles.removeButton}
                  aria-label={member.email ? `Remove ${member.email}` : "Remove member"}
                  onClick={() => onRemove(member.draftKey)}
                >
                  Remove
                </Button>
              </li>
            );
          })}
        </ul>
      )}
      <div>
        <Button size="sm" leadingIcon="plus" onClick={onAdd}>
          Add member
        </Button>
      </div>
      <p className={styles.note}>
        Functional roles apply only to this project. They do not change a person’s administrative
        access level.
      </p>
    </div>
  );
}
