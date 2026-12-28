import { useEffect, useMemo, useState } from "react";
import { useClientTable } from "../../../hooks/useClientTable";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import {
  loadPermissions,
  loadRoles,
  selectPermissions,
  selectRoles,
} from "../store/usersRolesSlice";
import type { Role } from "../types";
import { compareText, TABLE_PAGE_SIZE } from "../usersRolesLabels";

type RoleDialog = { mode: "closed" } | { mode: "create" } | { mode: "edit"; roleId: string };

function matchesSearch(role: Role, searchText: string): boolean {
  const query = searchText.trim().toLowerCase();
  if (!query) return true;
  return [role.name, role.description].some((field) => field.toLowerCase().includes(query));
}

/** The Roles tab: roles with their permission and user counts, plus the open dialogs. */
export function useRolesTab() {
  const dispatch = useAppDispatch();
  const roles = useAppSelector(selectRoles);
  const permissions = useAppSelector(selectPermissions);
  const [searchText, setSearchText] = useState("");
  const [dialog, setDialog] = useState<RoleDialog>({ mode: "closed" });
  const [viewedRoleId, setViewedRoleId] = useState<string | null>(null);
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null);

  useEffect(() => {
    void dispatch(loadRoles());
    void dispatch(loadPermissions());
  }, [dispatch]);

  const filteredRoles = useMemo(
    () => roles.items.filter((role) => matchesSearch(role, searchText)),
    [roles.items, searchText],
  );
  const comparers = useMemo(
    () => ({
      name: (first: Role, second: Role) => compareText(first.name, second.name),
      permissions: (first: Role, second: Role) =>
        first.permissionRefs.length - second.permissionRefs.length,
      users: (first: Role, second: Role) => (first.userCount ?? 0) - (second.userCount ?? 0),
    }),
    [],
  );
  const table = useClientTable({
    rows: filteredRoles,
    comparers,
    initialSort: { columnId: "name", direction: "ascending" },
    pageSize: TABLE_PAGE_SIZE,
    resetKey: searchText,
  });

  return {
    roles,
    permissions,
    totalCount: roles.items.length,
    isLoading: roles.status === "loading" || roles.status === "idle",
    errorMessage:
      roles.status === "failed" ? (roles.error?.message ?? "Couldn't load roles.") : null,
    reload: () => {
      void dispatch(loadRoles());
      void dispatch(loadPermissions());
    },
    searchText,
    setSearchText,
    table,
    dialog,
    openCreate: () => setDialog({ mode: "create" }),
    openEdit: (roleId: string) => setDialog({ mode: "edit", roleId }),
    closeDialog: () => setDialog({ mode: "closed" }),
    viewedRole: roles.items.find((role) => role.id === viewedRoleId) ?? null,
    viewRole: (roleId: string) => setViewedRoleId(roleId),
    closeRole: () => setViewedRoleId(null),
    pendingDeleteRole: roles.items.find((role) => role.id === pendingDeleteId) ?? null,
    requestDelete: (roleId: string) => setPendingDeleteId(roleId),
    cancelDelete: () => setPendingDeleteId(null),
  };
}
