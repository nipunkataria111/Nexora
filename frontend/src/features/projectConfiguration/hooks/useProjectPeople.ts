import { useEffect } from "react";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { describeUser } from "../api/peopleApi";
import {
  loadFunctionalRoles,
  loadProjectUsers,
  selectFunctionalRoles,
  selectFunctionalRolesError,
  selectFunctionalRolesStatus,
  selectProjectUsers,
  selectProjectUsersError,
  selectProjectUsersStatus,
} from "../store/projectConfigurationSlice";

function useLoadOnce(isNeeded: boolean, status: string, load: () => void) {
  useEffect(() => {
    if (isNeeded && status === "idle") load();
  }, [isNeeded, load, status]);
}

/**
 * Approved users for the project manager picker, shown as "Name (email)". Fetched once per
 * session, and only when `isNeeded` (e.g. while the section is being edited).
 */
export function useProjectUsers(isNeeded = true) {
  const dispatch = useAppDispatch();
  const users = useAppSelector(selectProjectUsers);
  const status = useAppSelector(selectProjectUsersStatus);
  const error = useAppSelector(selectProjectUsersError);
  useLoadOnce(isNeeded, status, () => void dispatch(loadProjectUsers()));

  return {
    users,
    userOptions: users.map((user) => ({
      value: user.email.toLowerCase(),
      label: describeUser(user),
    })),
    /** The same people keyed by user id, which is how the backend stores a project manager. */
    managerOptions: users.map((user) => ({ value: user.subject, label: describeUser(user) })),
    isLoading: status === "loading",
    errorMessage: error?.message ?? null,
  };
}

/** Functional role names for members (`GET /admin/roles`). Fetched once, only when needed. */
export function useFunctionalRoles(isNeeded = true) {
  const dispatch = useAppDispatch();
  const roles = useAppSelector(selectFunctionalRoles);
  const status = useAppSelector(selectFunctionalRolesStatus);
  const error = useAppSelector(selectFunctionalRolesError);
  useLoadOnce(isNeeded, status, () => void dispatch(loadFunctionalRoles()));

  return {
    roles,
    roleOptions: roles.map((role) => ({ value: role, label: role })),
    isLoading: status === "loading",
    errorMessage: error?.message ?? null,
  };
}
