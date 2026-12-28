import { useCallback, useEffect, useMemo, useRef } from "react";
import { useAuth } from "../auth/useAuth";
import { authConfig } from "../auth/authConfig";
import { useAppDispatch, useAppSelector } from "../store/hooks";
import { onAccessRefused } from "./authorizationEvents";
import { evaluateAccess } from "./evaluateAccess";
import { loadAuthorization, selectAuthorization } from "./authorizationSlice";
import type { AccessDecision, AccessRequirement, AuthorizationSnapshot } from "./types";

const REVALIDATE_ON_FOCUS_MS = 60_000;
/** A refusal is evidence that something changed: re-ask promptly, but not once per failing request of a burst. */
const REVALIDATE_ON_REFUSAL_MS = 2_000;

/** The signed-in user's access, plus the one function every guard goes through. */
export function useAuthorization() {
  const dispatch = useAppDispatch();
  const { isAuthenticated } = useAuth();
  const stored = useAppSelector(selectAuthorization);
  const projectListStatus = useAppSelector((state) => state.projects.listStatus);
  const storedActiveProjectId = useAppSelector((state) => state.projects.activeProjectId);
  // Until the project list is first known, which project project-actions refer to is unknown too (not "none"). A later reload of the list
  // keeps the known project: forgetting it would take the open page away from the user while it loads.
  const activeProjectId =
    storedActiveProjectId ??
    (projectListStatus === "idle" || projectListStatus === "loading" ? undefined : null);

  const snapshot: AuthorizationSnapshot = useMemo(() => {
    const profile = stored.accessTestProfile;
    if (authConfig.enableAccessTestMode && profile?.kind === "project-role") {
      // Preview as one role: the backend's own decisions for that role (simulate), for that project only.
      return {
        status: "ready",
        platform: {},
        projects: { [profile.projectId]: { status: "ready", actions: profile.actions } },
        implicitProject: {},
        activeProjectId: profile.projectId,
      };
    }
    const { status, platform, projects, implicitProject } = stored;
    return { status, platform, projects, implicitProject, activeProjectId };
  }, [stored, activeProjectId]);

  const check = useCallback(
    (requirement: AccessRequirement): AccessDecision =>
      evaluateAccess(requirement, snapshot, isAuthenticated),
    [snapshot, isAuthenticated],
  );
  const can = useCallback(
    (requirement: AccessRequirement) => check(requirement) === "granted",
    [check],
  );
  /** Re-asks the backend, e.g. after roles or role permissions changed. */
  const refresh = useCallback(() => dispatch(loadAuthorization()), [dispatch]);

  return { status: snapshot.status, check, can, refresh };
}

/**
 * Keeps the backend's answers current. Mounted once, around the app: it asks after sign-in, asks for each project the user switches to,
 * re-asks when the window regains focus (throttled), and re-asks whenever the backend refuses a request (so a control the backend no
 * longer allows disappears instead of failing again).
 */
export function useAuthorizationSync(): void {
  const dispatch = useAppDispatch();
  const { isAuthenticated } = useAuth();
  const stored = useAppSelector(selectAuthorization);
  const activeProjectId = useAppSelector((state) => state.projects.activeProjectId);
  const lastFocusRefresh = useRef(0);
  const lastRefusalRefresh = useRef(0);

  useEffect(() => {
    if (isAuthenticated && stored.status === "idle") void dispatch(loadAuthorization());
  }, [dispatch, isAuthenticated, stored.status]);

  useEffect(() => {
    if (
      isAuthenticated &&
      stored.status === "ready" &&
      activeProjectId &&
      !stored.projects[activeProjectId]
    ) {
      void dispatch(loadAuthorization({ projectId: activeProjectId }));
    }
  }, [dispatch, isAuthenticated, stored.status, stored.projects, activeProjectId]);

  useEffect(() => {
    if (!isAuthenticated) return undefined;
    const refresh = (last: { current: number }, gapMs: number) => {
      const now = Date.now();
      if (now - last.current < gapMs) return;
      last.current = now;
      void dispatch(loadAuthorization());
    };
    const onFocus = () => refresh(lastFocusRefresh, REVALIDATE_ON_FOCUS_MS);
    const stopRefusals = onAccessRefused(() =>
      refresh(lastRefusalRefresh, REVALIDATE_ON_REFUSAL_MS),
    );
    window.addEventListener("focus", onFocus);
    return () => {
      stopRefusals();
      window.removeEventListener("focus", onFocus);
    };
  }, [dispatch, isAuthenticated]);
}

/** The decision for one requirement. */
export function useAccess(requirement: AccessRequirement): AccessDecision {
  const { check } = useAuthorization();
  return check(requirement);
}

export const ACTION_DENIED_MESSAGE = "You don't have permission to do this.";

interface ActionAccess {
  isAllowed: boolean;
  /** Spread onto a button: it stays disabled, with a reason, until access is granted. */
  buttonProps: { disabled: boolean; title?: string };
}

/** Action-level authorization: only a granted requirement enables the control. */
export function useActionAccess(requirement: AccessRequirement): ActionAccess {
  const decision = useAccess(requirement);
  const isAllowed = decision === "granted";
  return {
    isAllowed,
    buttonProps: {
      disabled: !isAllowed,
      ...(decision === "denied" ? { title: ACTION_DENIED_MESSAGE } : {}),
    },
  };
}
