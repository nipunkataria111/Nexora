import { useState, type ReactNode } from "react";
import { StatusMessage } from "../components/StatusMessage";
import { AccessDenied } from "./AccessDenied";
import { useAuthorization } from "./useAuthorization";
import type { AccessRequirement } from "./types";

interface RouteGuardProps {
  requirement: AccessRequirement;
  children: ReactNode;
}

/**
 * Page-level authorization: wraps a route's element so a direct URL can't open a page the user
 * isn't allowed to use. UX only: the backend authorizes every request itself.
 */
export function RouteGuard({ requirement, children }: RouteGuardProps) {
  const { check, refresh } = useAuthorization();
  const decision = check(requirement);
  // The page already opened for this requirement: while the answer is being re-asked (e.g. a project switch) it stays on screen rather
  // than being torn down and reloaded. A definite "no" still closes it, and the backend refuses anything it must not do meanwhile.
  const [openedFor, setOpenedFor] = useState<AccessRequirement | null>(null);
  if (decision === "granted" && openedFor !== requirement) setOpenedFor(requirement);
  if (decision === "denied" && openedFor !== null) setOpenedFor(null);

  if (decision === "granted" || (decision === "pending" && openedFor === requirement))
    return children;
  if (decision === "pending") {
    return <StatusMessage tone="loading" message="Checking your access…" />;
  }
  if (decision === "unavailable") {
    return (
      <StatusMessage
        tone="error"
        message="We couldn't check your access. Please try again."
        retryLabel="Try again"
        onRetry={() => void refresh()}
      />
    );
  }
  return <AccessDenied />;
}
