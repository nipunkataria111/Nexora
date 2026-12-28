import { requireAction } from "../../../authorization";
import { useAuthorization } from "../../../authorization/useAuthorization";
import { Badge } from "../../../components/Badge";
import { DataTable, type DataTableColumn, type DataTableSort } from "../../../components/DataTable";
import type { IconName } from "../../../components/Icon";
import { IconButton } from "../../../components/IconButton";
import { EMPTY_VALUE } from "../../../utils/formatters";
import type { ApplicationUserRecord, UserStatusChangeKind } from "../types";
import {
  formatStatusLabel,
  getAvailableStatusChanges,
  getStatusTone,
  isRestrictiveChange,
  STATUS_CHANGE_ACTION,
} from "../userLifecycle";
import { describeUser, getAssignedRoleNames } from "../usersRolesLabels";
import { RoleNameChips } from "./RoleNameChips";
import styles from "./UsersTable.module.scss";

const CHANGE_ICON: Record<UserStatusChangeKind, IconName> = {
  approve: "user-check",
  reject: "close",
  disable: "lock",
  enable: "rotate-ccw",
};

const CHANGE_LABEL: Record<UserStatusChangeKind, string> = {
  approve: "Approve",
  reject: "Reject",
  disable: "Disable",
  enable: "Enable",
};

interface UsersTableProps {
  users: readonly ApplicationUserRecord[];
  isLoading: boolean;
  errorMessage: string | null;
  emptyMessage: string;
  onRetry: () => void;
  sort: DataTableSort;
  onSortChange: (columnId: string) => void;
  /** The user whose status change is in flight. */
  busySubject: string | null;
  /** Whether a row is the signed-in administrator's own account. */
  isCurrentUser: (user: ApplicationUserRecord) => boolean;
  onView: (user: ApplicationUserRecord) => void;
  onChangeStatus: (user: ApplicationUserRecord, kind: UserStatusChangeKind) => void;
}

export function UsersTable({
  users,
  isLoading,
  errorMessage,
  emptyMessage,
  onRetry,
  sort,
  onSortChange,
  busySubject,
  isCurrentUser,
  onView,
  onChangeStatus,
}: UsersTableProps) {
  const { can } = useAuthorization();

  /**
   * The changes this administrator may offer for the account: valid for its status, allowed by
   * their permissions, and never a way to lock themselves out.
   */
  function offeredChanges(user: ApplicationUserRecord): UserStatusChangeKind[] {
    return getAvailableStatusChanges(user.status).filter(
      (kind) =>
        can(requireAction(STATUS_CHANGE_ACTION[kind])) &&
        // the backend decided per account (its authority, the lifecycle state, never oneself); absent = not reported
        (user.allowedActions === undefined ||
          user.allowedActions.includes(STATUS_CHANGE_ACTION[kind])) &&
        !(isRestrictiveChange(kind) && isCurrentUser(user)),
    );
  }

  const columns: DataTableColumn<ApplicationUserRecord>[] = [
    { id: "name", header: "Name", isSortable: true, renderCell: (user) => describeUser(user) },
    {
      id: "email",
      header: "Email",
      isSortable: true,
      className: styles.emailColumn,
      renderCell: (user) => user.email || EMPTY_VALUE,
    },
    {
      id: "roles",
      header: "Assigned roles",
      renderCell: (user) => (
        <RoleNameChips
          roleNames={getAssignedRoleNames(user)}
          emptyLabel="No roles"
          label={`Roles assigned to ${describeUser(user)}`}
        />
      ),
    },
    {
      id: "status",
      header: "Status",
      isSortable: true,
      renderCell: (user) => (
        <span title={user.statusReason ? `Reason: ${user.statusReason}` : undefined}>
          <Badge tone={getStatusTone(user.status)}>
            {formatStatusLabel(user.status) || EMPTY_VALUE}
          </Badge>
        </span>
      ),
    },
    {
      id: "actions",
      header: "Actions",
      align: "end",
      renderCell: (user) => (
        <div className={styles.actions}>
          {offeredChanges(user).map((kind) => (
            <IconButton
              key={kind}
              icon={CHANGE_ICON[kind]}
              label={`${CHANGE_LABEL[kind]} ${describeUser(user)}`}
              disabled={busySubject === user.subject}
              onClick={() => onChangeStatus(user, kind)}
            />
          ))}
          <IconButton
            icon="eye"
            label={`View access for ${describeUser(user)}`}
            onClick={() => onView(user)}
          />
        </div>
      ),
    },
  ];

  return (
    <DataTable
      caption="Users"
      columns={columns}
      rows={users}
      getRowKey={(user) => user.subject}
      isLoading={isLoading}
      loadingMessage="Loading users…"
      emptyMessage={emptyMessage}
      errorMessage={errorMessage}
      retryLabel="Try again"
      onRetry={onRetry}
      sort={sort}
      onSortChange={onSortChange}
    />
  );
}
