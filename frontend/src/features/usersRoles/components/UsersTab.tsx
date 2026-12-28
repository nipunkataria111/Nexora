import { Pagination } from "../../../components/Pagination";
import { SearchInput } from "../../../components/SearchInput";
import { SelectInput } from "../../../components/SelectInput";
import { useUsersTab } from "../hooks/useUsersTab";
import { ApproveUserDialog } from "./ApproveUserDialog";
import { ListToolbar } from "./ListToolbar";
import { UserAccessDrawer } from "./UserAccessDrawer";
import { UsersTable } from "./UsersTable";
import { UserStatusDialog } from "./UserStatusDialog";

export function UsersTab() {
  const tab = useUsersTab();
  const { table } = tab;

  return (
    <>
      <ListToolbar label="Filter users">
        <SearchInput
          label="Search users"
          placeholder="Search by name or email"
          value={tab.searchText}
          onChange={(event) => tab.setSearchText(event.target.value)}
        />
        <SelectInput
          aria-label="Filter by status"
          options={tab.statusOptions}
          value={tab.statusFilter}
          onValueChange={tab.setStatusFilter}
        />
      </ListToolbar>

      <UsersTable
        users={table.pageRows}
        isLoading={tab.isLoading}
        errorMessage={tab.errorMessage}
        emptyMessage={
          tab.totalCount === 0 ? "No users yet." : "No users match your search or filters."
        }
        onRetry={tab.reload}
        sort={table.sort}
        onSortChange={table.toggleSort}
        busySubject={tab.busySubject}
        isCurrentUser={tab.isCurrentUser}
        onView={tab.viewUser}
        onChangeStatus={tab.requestChange}
      />
      <Pagination
        itemLabel="users"
        page={table.page}
        pageSize={table.pageSize}
        totalItems={table.totalRows}
        onPageChange={table.setPage}
      />

      {tab.viewedUser && (
        <UserAccessDrawer
          key={tab.viewedUser.subject}
          user={tab.viewedUser}
          onClose={tab.closeUser}
        />
      )}

      {tab.pendingApproval && (
        <ApproveUserDialog
          key={`approve-${tab.pendingApproval.subject}`}
          user={tab.pendingApproval}
          isConfirming={tab.busySubject === tab.pendingApproval.subject}
          onConfirm={(projectId, roleIds) => void tab.confirmApproval(projectId, roleIds)}
          onCancel={tab.cancelApproval}
        />
      )}

      {tab.pendingRestriction && (
        <UserStatusDialog
          key={`${tab.pendingRestriction.kind}-${tab.pendingRestriction.user.subject}`}
          user={tab.pendingRestriction.user}
          kind={tab.pendingRestriction.kind}
          isConfirming={tab.busySubject === tab.pendingRestriction.user.subject}
          onConfirm={(reason) => void tab.confirmRestriction(reason)}
          onCancel={tab.cancelRestriction}
        />
      )}
    </>
  );
}
