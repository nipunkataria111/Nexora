import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router";
import { loadSession } from "../auth/authSlice";
import { useAuth } from "../auth/useAuth";
import { useAuthorization, useAuthorizationSync } from "../authorization/useAuthorization";
import { StatusMessage } from "../components/StatusMessage";
import { useAppDispatch } from "../store/hooks";
import { ROUTE_PATHS } from "./routePaths";
import { authConfig } from "../auth/authConfig";
import { useAppSelector } from "../store/hooks";
import styles from "./ProtectedRoute.module.scss";

interface ProtectedRouteProps {
  children: ReactNode;
}

/** UX gate only — the backend is the real authority on every request. */
export function ProtectedRoute({ children }: ProtectedRouteProps) {
  const dispatch = useAppDispatch();
  const { status, user, unavailableMessage } = useAuth();
  const { status: authorizationStatus } = useAuthorization();
  const location = useLocation();
  const accessTestProfile = useAppSelector((state) => state.authorization.accessTestProfile);
  const isBackendAdministrator = user?.isAdmin === true;

  // Asks the backend what this user may do after sign-in, for each project they switch to, and again whenever it may have changed.
  useAuthorizationSync();

  // Restoring an Entra sign-in silently can take several seconds; never show a blank page meanwhile.
  if (status === "idle" || status === "loading") {
    return (
      <main className={styles.unavailable}>
        <StatusMessage tone="loading" message="Checking your sign-in…" />
      </main>
    );
  }
  // The session couldn't be checked (e.g. the backend is unreachable): retry, don't sign out.
  if (status === "unavailable") {
    return (
      <main className={styles.unavailable}>
        <StatusMessage
          tone="error"
          message={unavailableMessage ?? "We couldn't check your sign-in. Please try again."}
          retryLabel="Try again"
          onRetry={() => void dispatch(loadSession())}
        />
      </main>
    );
  }
  if (status !== "authenticated") {
    const from = `${location.pathname}${location.search}${location.hash}`;
    return <Navigate to={ROUTE_PATHS.signIn} replace state={{ from }} />;
  }
  if (
    authConfig.enableAccessTestMode &&
    authorizationStatus === "ready" &&
    isBackendAdministrator &&
    !accessTestProfile &&
    location.pathname !== ROUTE_PATHS.accessMode
  )
    return <Navigate to={ROUTE_PATHS.accessMode} replace />;
  // The shell shows the sidebar as the user may see it, so it waits for the answer (a failed
  // check doesn't block: the shell opens with only the screens that need no special access).
  if (authorizationStatus === "idle" || authorizationStatus === "loading") {
    return (
      <main className={styles.unavailable}>
        <StatusMessage tone="loading" message="Checking your access…" />
      </main>
    );
  }
  return children;
}
