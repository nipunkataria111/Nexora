import { useAccess, requireAction } from "../../../authorization";
import { DataTable, type DataTableColumn, type DataTableSort } from "../../../components/DataTable";
import { IconButton } from "../../../components/IconButton";
import { EMPTY_VALUE } from "../../../utils/formatters";
import { getPermissionLabel, resolvePermissionRefs } from "../permissionModel";
import type { Permission, Role } from "../types";
import { isRoleChangeable } from "../roleAccess";
import { pluralize } from "../usersRolesLabels";
import styles from "./RolesTable.module.scss";

const CAN_MANAGE_ROLES = requireAction("role.manage");

interface RolesTableProps {
  roles: readonly Role[];
  catalogue: readonly Permission[];
  isLoading: boolean;
  errorMessage: string | null;
  emptyMessage: string;
  onRetry: () => void;
  sort: DataTableSort;
  onSortChange: (columnId: string) => void;
  onView: (roleId: string) => void;
  onEdit: (roleId: string) => void;
  onDelete: (roleId: string) => void;
}

export function RolesTable({
  roles,
  catalogue,
  isLoading,
  errorMessage,
  emptyMessage,
  onRetry,
  sort,
  onSortChange,
  onView,
  onEdit,
  onDelete,
}: RolesTableProps) {
  const canManageRoles = useAccess(CAN_MANAGE_ROLES) === "granted";

  const columns: DataTableColumn<Role>[] = [
    { id: "name", header: "Role name", isSortable: true, renderCell: (role) => role.name },
    {
      id: "description",
      header: "Description",
      className: styles.descriptionColumn,
      renderCell: (role) => role.description || EMPTY_VALUE,
    },
    {
      id: "permissions",
      header: "Permissions",
      isSortable: true,
      renderCell: (role) => {
        const { resolved } = resolvePermissionRefs(role.permissionRefs, catalogue);
        return (
          <span title={resolved.map(getPermissionLabel).join(", ") || undefined}>
            {pluralize(role.permissionRefs.length, "permission")}
          </span>
        );
      },
    },
    {
      id: "users",
      header: "Assigned users",
      isSortable: true,
      renderCell: (role) => role.userCount ?? EMPTY_VALUE,
    },
    {
      id: "actions",
      header: "Actions",
      align: "end",
      renderCell: (role) => (
        <div className={styles.actions}>
          <IconButton icon="eye" label={`View ${role.name}`} onClick={() => onView(role.id)} />
          {canManageRoles && isRoleChangeable(role) && (
            <>
              <IconButton
                icon="pencil"
                label={`Edit ${role.name}`}
                onClick={() => onEdit(role.id)}
              />
              <IconButton
                icon="trash"
                label={`Delete ${role.name}`}
                onClick={() => onDelete(role.id)}
              />
            </>
          )}
        </div>
      ),
    },
  ];

  return (
    <DataTable
      caption="Roles"
      columns={columns}
      rows={roles}
      getRowKey={(role) => role.id}
      isLoading={isLoading}
      loadingMessage="Loading roles…"
      emptyMessage={emptyMessage}
      errorMessage={errorMessage}
      retryLabel="Try again"
      onRetry={onRetry}
      sort={sort}
      onSortChange={onSortChange}
    />
  );
}
