import { useState } from "react";
import { useAccess, requireAction } from "../../../authorization";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { IconButton } from "../../../components/IconButton";
import type { ProjectRoleAssignment, Role } from "../types";
import { RoleChecklist } from "./RoleChecklist";
import styles from "./UserAccessDrawer.module.scss";

const CAN_ASSIGN_ROLES = requireAction("platform.administer");

interface ProjectAccessCardProps {
  assignment: ProjectRoleAssignment;
  projectLabel: string;
  availableRoles: readonly Role[];
  isBusy: boolean;
  onAssignRoles: (roleIds: string[]) => Promise<boolean>;
  onRequestRemoveRole: (role: Role) => void;
  onRequestRemoveProject: () => void;
}

/**
 * One project's roles for the user. Changing them needs `role.assign`: without it the card is a
 * read-only list, with no controls to hide behind a disabled state.
 */
export function ProjectAccessCard({
  assignment,
  projectLabel,
  availableRoles,
  isBusy,
  onAssignRoles,
  onRequestRemoveRole,
  onRequestRemoveProject,
}: ProjectAccessCardProps) {
  const canAssignRoles = useAccess(CAN_ASSIGN_ROLES) === "granted";
  const [selectedRoleIds, setSelectedRoleIds] = useState<string[]>([]);
  const heldRoleIds = new Set(assignment.roles.map((role) => role.id));
  const assignableRoles = availableRoles.filter((role) => !heldRoleIds.has(role.id));

  async function handleAssign() {
    if (await onAssignRoles(selectedRoleIds)) setSelectedRoleIds([]);
  }

  return (
    <section className={styles.projectCard} aria-label={`Access in ${projectLabel}`}>
      <header className={styles.projectHeader}>
        <h4 className={styles.projectTitle}>{projectLabel}</h4>
        {canAssignRoles && (
          <Button
            size="sm"
            variant="ghost"
            disabled={isBusy}
            aria-label={`Remove from ${projectLabel}`}
            onClick={onRequestRemoveProject}
          >
            Remove from project
          </Button>
        )}
      </header>

      {assignment.roles.length === 0 ? (
        <p className={styles.hint}>No roles in this project.</p>
      ) : (
        <ul className={styles.heldRoles} aria-label={`Roles in ${projectLabel}`}>
          {assignment.roles.map((role) => (
            <li key={role.id} className={styles.heldRole}>
              <Badge tone="info">{role.name}</Badge>
              {canAssignRoles && (
                <IconButton
                  icon="close"
                  variant="compact"
                  label={`Remove ${role.name} from ${projectLabel}`}
                  disabled={isBusy}
                  onClick={() => onRequestRemoveRole(role)}
                />
              )}
            </li>
          ))}
        </ul>
      )}

      {canAssignRoles && (
        <>
          <RoleChecklist
            legend={`Add roles in ${projectLabel}`}
            roles={assignableRoles}
            selectedRoleIds={selectedRoleIds}
            disabled={isBusy}
            emptyMessage="Every available role is already assigned here."
            onChange={setSelectedRoleIds}
          />
          {assignableRoles.length > 0 && (
            <Button
              variant="primary"
              size="sm"
              disabled={isBusy || selectedRoleIds.length === 0}
              aria-label={`Assign selected roles in ${projectLabel}`}
              onClick={() => void handleAssign()}
            >
              Assign selected
            </Button>
          )}
        </>
      )}
    </section>
  );
}
