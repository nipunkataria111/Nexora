import { DataTable, type DataTableColumn } from "../../../components/DataTable";
import { IconButton } from "../../../components/IconButton";
import { Panel } from "../../../components/Panel";
import { SearchInput } from "../../../components/SearchInput";
import { SelectInput } from "../../../components/SelectInput";
import { StatusMessage } from "../../../components/StatusMessage";
import { EMPTY_VALUE } from "../../../utils/formatters";
import { usePermissionsTab } from "../hooks/usePermissionsTab";
import { getPermissionLabel } from "../permissionModel";
import type { Permission } from "../types";
import { pluralize } from "../usersRolesLabels";
import { ListToolbar } from "./ListToolbar";
import { PermissionDetailDrawer } from "./PermissionDetailDrawer";
import styles from "./PermissionsTab.module.scss";

/** The permission catalogue, read-only: the backend has no way to create or change permissions. */
export function PermissionsTab() {
  const tab = usePermissionsTab();

  const columns: DataTableColumn<Permission>[] = [
    {
      id: "name",
      header: "Permission",
      renderCell: (permission) => getPermissionLabel(permission),
    },
    {
      id: "code",
      header: "Code",
      renderCell: (permission) =>
        permission.code ? <code className={styles.code}>{permission.code}</code> : EMPTY_VALUE,
    },
    {
      id: "description",
      header: "Description",
      renderCell: (permission) => permission.description || EMPTY_VALUE,
    },
    {
      id: "actions",
      header: "Actions",
      align: "end",
      renderCell: (permission) => (
        <IconButton
          icon="eye"
          label={`View ${getPermissionLabel(permission)}`}
          onClick={() => tab.viewPermission(permission)}
        />
      ),
    },
  ];

  function renderGroups() {
    if (tab.isLoading) return <StatusMessage tone="loading" message="Loading permissions…" />;
    if (tab.errorMessage) {
      return (
        <StatusMessage
          tone="error"
          message={tab.errorMessage}
          retryLabel="Try again"
          onRetry={tab.reload}
        />
      );
    }
    if (tab.groups.length === 0) {
      return (
        <p className={styles.empty}>
          {tab.totalCount === 0
            ? "The backend has no permissions defined yet."
            : "No permissions match your search or filters."}
        </p>
      );
    }
    return tab.groups.map((group) => (
      <Panel
        key={group.category}
        title={group.category}
        subtitle={pluralize(group.permissions.length, "permission")}
        bodySpacing="flush"
      >
        <DataTable
          isEmbedded
          caption={`${group.category} permissions`}
          columns={columns}
          rows={group.permissions}
          getRowKey={(permission) => permission.id}
          isLoading={false}
          loadingMessage=""
          emptyMessage=""
        />
      </Panel>
    ));
  }

  return (
    <>
      <ListToolbar label="Filter permissions">
        <SearchInput
          label="Search permissions"
          placeholder="Search by name, code or description"
          value={tab.searchText}
          onChange={(event) => tab.setSearchText(event.target.value)}
        />
        <SelectInput
          aria-label="Filter by category"
          options={tab.categoryOptions}
          value={tab.categoryFilter}
          onValueChange={tab.setCategoryFilter}
        />
      </ListToolbar>

      <div className={styles.groups}>{renderGroups()}</div>

      {tab.viewedPermission && (
        <PermissionDetailDrawer
          key={tab.viewedPermission.id}
          permission={tab.viewedPermission}
          grantingRoles={tab.findRolesGranting(tab.viewedPermission)}
          onClose={tab.closePermission}
        />
      )}
    </>
  );
}
