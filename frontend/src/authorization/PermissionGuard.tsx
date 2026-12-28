import type { ReactNode } from "react";
import { useAccess } from "./useAuthorization";
import type { AccessRequirement } from "./types";

interface PermissionGuardProps {
  requirement: AccessRequirement;
  /** Shown while access is denied, pending or unavailable. Nothing by default. */
  fallback?: ReactNode;
  children: ReactNode;
}

/** Component-level authorization: renders its children only once access is granted. */
export function PermissionGuard({ requirement, fallback = null, children }: PermissionGuardProps) {
  return useAccess(requirement) === "granted" ? children : fallback;
}
