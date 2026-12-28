import { useEffect, useMemo, useState } from "react";
import { useAuth } from "../../../auth/useAuth";
import { requireAction } from "../../../authorization";
import { useAuthorization } from "../../../authorization/useAuthorization";
import { useClientTable } from "../../../hooks/useClientTable";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { addUserToProject } from "../api/usersApi";
import { changeUserStatus, loadUsers, selectUsers } from "../store/usersRolesSlice";
import type { ApplicationUserRecord, UserStatusChange, UserStatusChangeKind } from "../types";
import { formatStatusLabel } from "../userLifecycle";
import {
  ALL_FILTER_VALUE,
  buildFilterOptions,
  compareText,
  describeUser,
  TABLE_PAGE_SIZE,
} from "../usersRolesLabels";
import { notifyFailure } from "./notifyFailure";

const COMPARERS = {
  name: (first: ApplicationUserRecord, second: ApplicationUserRecord) =>
    compareText(describeUser(first), describeUser(second)),
  email: (first: ApplicationUserRecord, second: ApplicationUserRecord) =>
    compareText(first.email, second.email),
  status: (first: ApplicationUserRecord, second: ApplicationUserRecord) =>
    compareText(first.status, second.status),
};

const DONE_LABEL: Record<UserStatusChangeKind, string> = {
  approve: "approved",
  reject: "rejected",
  disable: "disabled",
  enable: "enabled",
};

function matchesSearch(user: ApplicationUserRecord, searchText: string): boolean {
  const query = searchText.trim().toLowerCase();
  if (!query) return true;
  return [user.displayName, user.email].some((field) => field.toLowerCase().includes(query));
}

/** A reject or disable waiting for the administrator to confirm (and optionally explain). */
export interface PendingRestriction {
  user: ApplicationUserRecord;
  kind: "reject" | "disable";
}

const CAN_ASSIGN_ROLES = requireAction("platform.administer");

/** The Users tab: loads users, searches, filters, sorts and pages them in memory, and changes status. */
export function useUsersTab() {
  const dispatch = useAppDispatch();
  const { user: currentUser } = useAuth();
  const { can } = useAuthorization();
  const users = useAppSelector(selectUsers);
  const [searchText, setSearchText] = useState("");
  const [statusFilter, setStatusFilter] = useState(ALL_FILTER_VALUE);
  const [viewedSubject, setViewedSubject] = useState<string | null>(null);
  const [busySubject, setBusySubject] = useState<string | null>(null);
  const [pendingRestriction, setPendingRestriction] = useState<PendingRestriction | null>(null);
  const [pendingApproval, setPendingApproval] = useState<ApplicationUserRecord | null>(null);

  useEffect(() => {
    void dispatch(loadUsers());
  }, [dispatch]);

  const statusOptions = useMemo(
    () =>
      buildFilterOptions(
        "All statuses",
        users.items.map((user) => user.status),
        formatStatusLabel,
      ),
    [users.items],
  );
  const filteredUsers = useMemo(
    () =>
      users.items.filter(
        (user) =>
          matchesSearch(user, searchText) &&
          (statusFilter === ALL_FILTER_VALUE || user.status === statusFilter),
      ),
    [users.items, searchText, statusFilter],
  );
  const table = useClientTable({
    rows: filteredUsers,
    comparers: COMPARERS,
    initialSort: { columnId: "name", direction: "ascending" },
    pageSize: TABLE_PAGE_SIZE,
    resetKey: `${searchText}|${statusFilter}`,
  });

  /** Whether `user` is the signed-in administrator, who must not lock themselves out. */
  function isCurrentUser(user: ApplicationUserRecord): boolean {
    return Boolean(currentUser?.id) && currentUser?.id === user.subject;
  }

  /** Runs a change; resolves whether the backend accepted it. */
  async function applyChange(user: ApplicationUserRecord, change: UserStatusChange) {
    setBusySubject(user.subject);
    try {
      await dispatch(changeUserStatus({ subject: user.subject, change })).unwrap();
      dispatch(toastShown(`${describeUser(user)} was ${DONE_LABEL[change.kind]}.`, "success"));
      return true;
    } catch (rejection) {
      notifyFailure(dispatch, rejection);
      // The account may have been changed by another administrator in the meantime.
      void dispatch(loadUsers());
      return false;
    } finally {
      setBusySubject(null);
    }
  }

  /**
   * Enable acts at once; reject and disable ask for confirmation. Approve first asks for a project
   * to put the user in (an approved user in no project sees an empty app) — unless this
   * administrator can't assign roles, in which case it approves on its own as before.
   */
  function requestChange(user: ApplicationUserRecord, kind: UserStatusChangeKind) {
    if (kind === "reject" || kind === "disable") {
      setPendingRestriction({ user, kind });
    } else if (kind === "approve" && can(CAN_ASSIGN_ROLES)) {
      setPendingApproval(user);
    } else {
      void applyChange(user, { kind });
    }
  }

  /** Adds the user to the chosen project (with its initial roles), then approves the account. */
  async function confirmApproval(projectId: string, roleIds: string[]) {
    if (!pendingApproval) return;
    const user = pendingApproval;
    setBusySubject(user.subject);
    try {
      await addUserToProject(user.subject, projectId, roleIds);
    } catch (rejection) {
      // Stays open, so the administrator can pick another project and try again.
      notifyFailure(dispatch, rejection);
      setBusySubject(null);
      return;
    }
    await applyChange(user, { kind: "approve" });
    // Closed on failure too: the user is already in the project, the error toast says why the
    // approval failed, and the reload shows what the backend holds.
    setPendingApproval(null);
  }

  async function confirmRestriction(reason: string) {
    if (!pendingRestriction) return;
    const { user, kind } = pendingRestriction;
    await applyChange(user, { kind, reason });
    // Closed on failure too: the error toast says why, and the reload shows what the backend holds.
    setPendingRestriction(null);
  }

  return {
    users,
    totalCount: users.items.length,
    isLoading: users.status === "loading" || users.status === "idle",
    errorMessage:
      users.status === "failed" ? (users.error?.message ?? "Couldn't load users.") : null,
    reload: () => void dispatch(loadUsers()),
    searchText,
    setSearchText,
    statusFilter,
    setStatusFilter,
    statusOptions: statusOptions.some((option) => option.value === statusFilter)
      ? statusOptions
      : [...statusOptions, { value: statusFilter, label: formatStatusLabel(statusFilter) }],
    table,
    viewedUser: users.items.find((user) => user.subject === viewedSubject) ?? null,
    viewUser: (user: ApplicationUserRecord) => setViewedSubject(user.subject),
    closeUser: () => setViewedSubject(null),
    busySubject,
    isCurrentUser,
    requestChange,
    pendingApproval,
    confirmApproval,
    cancelApproval: () => setPendingApproval(null),
    pendingRestriction,
    confirmRestriction,
    cancelRestriction: () => setPendingRestriction(null),
  };
}
