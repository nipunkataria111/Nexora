import { useEffect, useMemo, useState } from "react";
import { Navigate, useNavigate } from "react-router";
import { apiRequest } from "../api/apiClient";
import { authConfig } from "../auth/authConfig";
import { useAuth } from "../auth/useAuth";
import { accessTestProfileSelected, type AccessTestProfile } from "../authorization";
import { simulateCapabilities } from "../authorization/capabilitiesApi";
import { Button } from "../components/Button";
import { SelectInput } from "../components/SelectInput";
import { StatusMessage } from "../components/StatusMessage";
import { useAppDispatch } from "../store/hooks";
import { ROUTE_PATHS } from "../router/routePaths";
import { switchActiveProject } from "../features/projects/store/projectsSlice";
import { isObject } from "../utils/guards";
import { fetchProjects } from "../features/projects/api/projectsApi";
import styles from "./AccessModePage.module.scss";

interface RoleRecord {
  name: string;
  permissions: string[];
}

export default function AccessModePage() {
  const { user } = useAuth();
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const isAdministrator = user?.isAdmin === true;
  const [roles, setRoles] = useState<RoleRecord[]>([]);
  const [projectNames, setProjectNames] = useState<Record<string, string>>({});
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState("");
  const [mode, setMode] = useState<"administrator" | "project-role">(
    user?.isAdmin ? "administrator" : "project-role",
  );
  const [projectId, setProjectId] = useState(user?.assignedProjects[0]?.projectId ?? "");
  const assignedProjects = user?.assignedProjects ?? [];
  const selectedProject = assignedProjects.find((project) => project.projectId === projectId);
  const eligibleRoles = useMemo(
    () =>
      roles.filter((role) =>
        selectedProject?.roleNames.some((name) => name.toLowerCase() === role.name.toLowerCase()),
      ),
    [roles, selectedProject],
  );
  const [roleName, setRoleName] = useState("");
  const selectedRole = eligibleRoles.find((role) => role.name === roleName) ?? eligibleRoles[0];

  useEffect(() => {
    if (!authConfig.enableAccessTestMode || !isAdministrator) {
      setIsLoading(false);
      return;
    }
    let cancelled = false;
    void Promise.all([apiRequest("/roles?scope=project&limit=200"), fetchProjects()])
      .then(([payload, projects]) => {
        if (!cancelled) {
          setProjectNames(
            Object.fromEntries(projects.map((project) => [project.id, project.name])),
          );
          setRoles(
            isObject(payload) && Array.isArray(payload.items)
              ? payload.items
                  .filter(isObject)
                  .map((role) => ({
                    name: typeof role.name === "string" ? role.name : "",
                    permissions: Array.isArray(role.permissions)
                      ? role.permissions.filter(
                          (permission): permission is string => typeof permission === "string",
                        )
                      : [],
                  }))
                  .filter((role) => role.name)
              : [],
          );
          setIsLoading(false);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setError(
            "We couldn't load your assigned roles. Try again or ask an administrator to assign a project role first.",
          );
          setIsLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [isAdministrator]);

  if (!authConfig.enableAccessTestMode || !isAdministrator || !user)
    return <Navigate to={ROUTE_PATHS.root} replace />;

  function selectProfile(profile: AccessTestProfile) {
    dispatch(accessTestProfileSelected(profile));
    if (profile.kind === "project-role") dispatch(switchActiveProject(profile.projectId));
    navigate(ROUTE_PATHS.root, { replace: true });
  }

  /** The backend works out what a holder of the role may do; the preview only shows that answer. */
  async function previewRole(project: { projectId: string }, role: RoleRecord) {
    try {
      const simulated = await simulateCapabilities(role.permissions);
      selectProfile({
        kind: "project-role",
        projectId: project.projectId,
        projectName: projectNames[project.projectId] ?? project.projectId,
        roleName: role.name,
        actions: { ...simulated.project },
      });
    } catch {
      setError("We couldn't work out what that role may do. Try again.");
    }
  }

  return (
    <main className={styles.page}>
      <section className={styles.card}>
        <p className={styles.eyebrow}>LOCAL ACCESS PREVIEW</p>
        <h1>Choose a role to preview</h1>
        <p className={styles.description}>
          Choose a role for this session. You can preview the administrator UI or use one of your
          assigned project roles.
        </p>
        <div className={styles.securityNote} role="note">
          This changes frontend navigation, project choices, and permission-gated controls for this
          browser tab. API requests still use your administrator account.
        </div>
        <div className={styles.modeChoices}>
          {user.isAdmin && (
            <Button
              variant={mode === "administrator" ? "primary" : "secondary"}
              onClick={() => setMode("administrator")}
            >
              Administrator
            </Button>
          )}
          <Button
            variant={mode === "project-role" ? "primary" : "secondary"}
            onClick={() => setMode("project-role")}
          >
            Project role
          </Button>
        </div>
        {mode === "administrator" && user.isAdmin ? (
          <Button variant="primary" onClick={() => selectProfile({ kind: "administrator" })}>
            Continue as administrator
          </Button>
        ) : isLoading ? (
          <StatusMessage tone="loading" message="Loading assigned roles…" />
        ) : error ? (
          <StatusMessage
            tone="error"
            message={error}
            retryLabel="Try again"
            onRetry={() => window.location.reload()}
          />
        ) : assignedProjects.length === 0 ? (
          <p className={styles.permissionSummary}>
            This account has no project role assignments yet. Use the administrator view to assign a
            role to your account, then sign in again.
          </p>
        ) : (
          <div className={styles.roleForm}>
            <div>
              <span>Assigned project</span>
              <SelectInput
                aria-label="Assigned project"
                options={assignedProjects.map((project) => ({
                  value: project.projectId,
                  label: projectNames[project.projectId] ?? project.projectId,
                }))}
                value={projectId}
                onValueChange={(value) => {
                  setProjectId(value);
                  setRoleName("");
                }}
              />
            </div>
            <div>
              <span>Assigned role</span>
              <SelectInput
                aria-label="Assigned role"
                options={eligibleRoles.map((role) => ({ value: role.name, label: role.name }))}
                value={selectedRole?.name ?? ""}
                onValueChange={setRoleName}
              />
            </div>
            {selectedRole ? (
              <p className={styles.permissionSummary}>
                {selectedRole.permissions.length} permissions will be enabled for this preview.
              </p>
            ) : (
              <p className={styles.permissionSummary}>
                No matching assigned role was found for this project.
              </p>
            )}
            <Button
              variant="primary"
              disabled={!selectedProject || !selectedRole}
              onClick={() =>
                selectedProject && selectedRole && void previewRole(selectedProject, selectedRole)
              }
            >
              Continue with this role
            </Button>
          </div>
        )}
      </section>
    </main>
  );
}
