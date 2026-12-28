import { PermissionGuard, requireAction } from "../../../authorization";
import { Button } from "../../../components/Button";
import { Pagination } from "../../../components/Pagination";
import { SearchInput } from "../../../components/SearchInput";
import { useRolesTab } from "../hooks/useRolesTab";
import { DeleteRoleDialog } from "./DeleteRoleDialog";
import { ListToolbar } from "./ListToolbar";
import { RoleDetailDrawer } from "./RoleDetailDrawer";
import { RoleEditorModal } from "./RoleEditorModal";
import { RolesTable } from "./RolesTable";

const CAN_MANAGE_ROLES = requireAction("role.manage");

export function RolesTab() {
  const tab = useRolesTab();
  const { table } = tab;
  const catalogue = tab.permissions.items;

  const { dialog } = tab;
  const editedRole =
    dialog.mode === "edit"
      ? (tab.roles.items.find((role) => role.id === dialog.roleId) ?? null)
      : null;

  const isEditorOpen = dialog.mode === "create" || editedRole !== null;
  const isCatalogueLoading =
    tab.permissions.status === "loading" || tab.permissions.status === "idle";
  const catalogueError =
    tab.permissions.status === "failed"
      ? (tab.permissions.error?.message ?? "Couldn't load permissions.")
      : null;

  return (
    <>
      <ListToolbar
        label="Filter roles"
        actions={
          <PermissionGuard requirement={CAN_MANAGE_ROLES}>
            <Button variant="primary" leadingIcon="plus" onClick={tab.openCreate}>
              Create role
            </Button>
          </PermissionGuard>
        }
      >
        <SearchInput
          label="Search roles"
          placeholder="Search by name or description"
          value={tab.searchText}
          onChange={(event) => tab.setSearchText(event.target.value)}
        />
      </ListToolbar>

      <RolesTable
        roles={table.pageRows}
        catalogue={catalogue}
        isLoading={tab.isLoading}
        errorMessage={tab.errorMessage}
        emptyMessage={
          tab.totalCount === 0
            ? "No roles yet. Create one to start granting permissions."
            : "No roles match your search."
        }
        onRetry={tab.reload}
        sort={table.sort}
        onSortChange={table.toggleSort}
        onView={tab.viewRole}
        onEdit={tab.openEdit}
        onDelete={tab.requestDelete}
      />
      <Pagination
        itemLabel="roles"
        page={table.page}
        pageSize={table.pageSize}
        totalItems={table.totalRows}
        onPageChange={table.setPage}
      />

      {tab.viewedRole && (
        <RoleDetailDrawer
          key={tab.viewedRole.id}
          role={tab.viewedRole}
          catalogue={catalogue}
          onClose={tab.closeRole}
          onEdit={tab.openEdit}
          onDelete={tab.requestDelete}
        />
      )}

      {isEditorOpen && (
        <RoleEditorModal
          key={editedRole?.id ?? "new-role"}
          existingRole={editedRole}
          catalogue={catalogue}
          isCatalogueLoading={isCatalogueLoading}
          catalogueError={catalogueError}
          onRetryCatalogue={tab.reload}
          onClose={tab.closeDialog}
        />
      )}

      {tab.pendingDeleteRole && (
        <DeleteRoleDialog
          role={tab.pendingDeleteRole}
          assignedUserCount={tab.pendingDeleteRole.userCount}
          onCancel={tab.cancelDelete}
          onDeleted={(roleId) => {
            tab.cancelDelete();
            if (tab.viewedRole?.id === roleId) tab.closeRole();
          }}
        />
      )}
    </>
  );
}
