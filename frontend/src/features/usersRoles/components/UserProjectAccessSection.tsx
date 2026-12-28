import { useState } from "react";
import { useAccess, requireAction } from "../../../authorization";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { StatusMessage } from "../../../components/StatusMessage";
import { useUserAccess } from "../hooks/useUserAccess";
import type { ApplicationUserRecord, Role } from "../types";
import { describeUser } from "../usersRolesLabels";
import { AddToProjectForm } from "./AddToProjectForm";
import { ProjectAccessCard } from "./ProjectAccessCard";
import styles from "./UserAccessDrawer.module.scss";

type PendingRemoval =
  { kind: "role"; projectId: string; role: Role } | { kind: "project"; projectId: string };

const CAN_ASSIGN_ROLES = requireAction("platform.administer");

interface UserProjectAccessSectionProps {
  user: ApplicationUserRecord;
}

/**
 * A user's project access: view, assign and remove roles, add to or leave projects. It reads the
 * admin role endpoints (`role.view`), so the drawer only mounts it for people who hold that; the
 * controls that change access further need `role.assign`.
 */
export function UserProjectAccessSection({ user }: UserProjectAccessSectionProps) {
  const access = useUserAccess(user);
  const canAssignRoles = useAccess(CAN_ASSIGN_ROLES) === "granted";
  const [pendingRemoval, setPendingRemoval] = useState<PendingRemoval | null>(null);
  const userName = describeUser(user);

  const assignments = access.loadState.status === "ready" ? access.loadState.assignments : [];
  const labelFor = (projectId: string) => access.projectNames.get(projectId) || projectId;
  const joinedProjectIds = new Set(assignments.map((assignment) => assignment.projectId));
  const joinableProjects = access.projects.filter((project) => !joinedProjectIds.has(project.id));

  async function confirmRemoval() {
    if (!pendingRemoval) return;
    if (pendingRemoval.kind === "role") {
      await access.removeRole(
        pendingRemoval.projectId,
        pendingRemoval.role.id,
        pendingRemoval.role.name,
      );
    } else {
      await access.removeFromProject(pendingRemoval.projectId);
    }
    // Closed on failure too: the error toast says why, and the reload shows what the backend holds.
    setPendingRemoval(null);
  }

  function renderAccess() {
    if (access.loadState.status === "loading") {
      return <StatusMessage tone="loading" message="Loading project access…" />;
    }
    if (access.loadState.status === "failed") {
      return (
        <StatusMessage
          tone="error"
          message={access.loadState.message}
          retryLabel="Try again"
          onRetry={access.reload}
        />
      );
    }
    if (assignments.length === 0) {
      return <p className={styles.hint}>This user isn't in any project yet.</p>;
    }
    return assignments.map((assignment) => (
      <ProjectAccessCard
        key={assignment.projectId}
        assignment={assignment}
        projectLabel={labelFor(assignment.projectId)}
        availableRoles={access.availableRoles}
        isBusy={access.isBusy}
        onAssignRoles={(roleIds) => access.assignRoles(assignment.projectId, roleIds)}
        onRequestRemoveRole={(role) =>
          setPendingRemoval({ kind: "role", projectId: assignment.projectId, role })
        }
        onRequestRemoveProject={() =>
          setPendingRemoval({ kind: "project", projectId: assignment.projectId })
        }
      />
    ));
  }

  return (
    <>
      <section className={styles.section} aria-labelledby="user-access-heading">
        <h3 id="user-access-heading" className={styles.sectionTitle}>
          Project access
        </h3>
        {renderAccess()}
      </section>

      {canAssignRoles && access.loadState.status === "ready" && (
        <section className={styles.section} aria-labelledby="user-add-project-heading">
          <h3 id="user-add-project-heading" className={styles.sectionTitle}>
            Add to a project
          </h3>
          <AddToProjectForm
            projects={joinableProjects}
            roles={access.availableRoles}
            isBusy={access.isBusy}
            onAdd={access.addToProject}
          />
        </section>
      )}

      {pendingRemoval && (
        <ConfirmDialog
          title={pendingRemoval.kind === "role" ? "Remove role?" : "Remove from project?"}
          message={
            pendingRemoval.kind === "role"
              ? `${userName} will lose the ${pendingRemoval.role.name} role in ${labelFor(pendingRemoval.projectId)} and the permissions it grants there.`
              : `${userName} will lose access to ${labelFor(pendingRemoval.projectId)}, including every role they hold in it.`
          }
          confirmLabel="Remove"
          cancelLabel="Cancel"
          closeLabel="Close"
          isConfirming={access.isBusy}
          onConfirm={() => void confirmRemoval()}
          onCancel={() => setPendingRemoval(null)}
        />
      )}
    </>
  );
}
