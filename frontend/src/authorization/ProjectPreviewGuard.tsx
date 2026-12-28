import type { ReactNode } from "react";
import { Navigate, useParams } from "react-router";
import { useAppSelector } from "../store/hooks";
import { ROUTE_PATHS } from "../router/routePaths";

/** Keeps project URLs inside the one project selected for the local access preview. */
export function ProjectPreviewGuard({ children }: { children: ReactNode }) {
  const { projectId } = useParams();
  const profile = useAppSelector((state) => state.authorization.accessTestProfile);
  if (profile?.kind === "project-role" && projectId !== profile.projectId) {
    return <Navigate to={ROUTE_PATHS.projectConfiguration} replace />;
  }
  return children;
}
