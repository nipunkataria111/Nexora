import { useEffect, useMemo, useState } from "react";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import {
  getPermissionCategory,
  groupPermissionsByCategory,
  matchesPermissionSearch,
  resolvePermissionRefs,
} from "../permissionModel";
import {
  loadPermissions,
  loadRoles,
  selectPermissions,
  selectRoles,
} from "../store/usersRolesSlice";
import type { Permission, Role } from "../types";
import { ALL_FILTER_VALUE, buildFilterOptions } from "../usersRolesLabels";

/** The Permissions tab: the read-only catalogue, grouped by the backend's categories. */
export function usePermissionsTab() {
  const dispatch = useAppDispatch();
  const permissions = useAppSelector(selectPermissions);
  const roles = useAppSelector(selectRoles);
  const [searchText, setSearchText] = useState("");
  const [categoryFilter, setCategoryFilter] = useState(ALL_FILTER_VALUE);
  const [viewedPermissionId, setViewedPermissionId] = useState<string | null>(null);

  useEffect(() => {
    void dispatch(loadPermissions());
    // Roles are needed to show which of them grant a permission.
    void dispatch(loadRoles());
  }, [dispatch]);

  const categoryOptions = useMemo(
    () => buildFilterOptions("All categories", permissions.items.map(getPermissionCategory)),
    [permissions.items],
  );
  const visiblePermissions = useMemo(
    () =>
      permissions.items.filter(
        (permission) =>
          matchesPermissionSearch(permission, searchText) &&
          (categoryFilter === ALL_FILTER_VALUE ||
            getPermissionCategory(permission) === categoryFilter),
      ),
    [permissions.items, searchText, categoryFilter],
  );
  const groups = useMemo(
    () => groupPermissionsByCategory(visiblePermissions),
    [visiblePermissions],
  );

  const viewedPermission =
    permissions.items.find((permission) => permission.id === viewedPermissionId) ?? null;

  return {
    permissions,
    totalCount: permissions.items.length,
    visibleCount: visiblePermissions.length,
    isLoading: permissions.status === "loading" || permissions.status === "idle",
    errorMessage:
      permissions.status === "failed"
        ? (permissions.error?.message ?? "Couldn't load permissions.")
        : null,
    reload: () => void dispatch(loadPermissions()),
    searchText,
    setSearchText,
    categoryFilter,
    setCategoryFilter,
    categoryOptions: categoryOptions.some((option) => option.value === categoryFilter)
      ? categoryOptions
      : [...categoryOptions, { value: categoryFilter, label: categoryFilter }],
    groups,
    viewedPermission,
    viewPermission: (permission: Permission) => setViewedPermissionId(permission.id),
    closePermission: () => setViewedPermissionId(null),
    /** Roles that grant the permission (`null` until the roles are available). */
    findRolesGranting: (permission: Permission): Role[] | null =>
      roles.status === "succeeded"
        ? roles.items.filter(
            (role) => resolvePermissionRefs(role.permissionRefs, [permission]).resolved.length > 0,
          )
        : null,
  };
}
