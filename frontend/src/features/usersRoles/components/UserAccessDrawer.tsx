import { useAccess, requireAction } from "../../../authorization";
import { Badge } from "../../../components/Badge";
import { DefinitionList, type DefinitionItem } from "../../../components/DefinitionList";
import { Modal } from "../../../components/Modal";
import { EMPTY_VALUE, formatDateTime } from "../../../utils/formatters";
import type { ApplicationUserRecord } from "../types";
import { formatStatusLabel, getStatusTone } from "../userLifecycle";
import { describeUser, getAssignedRoleNames } from "../usersRolesLabels";
import styles from "./UserAccessDrawer.module.scss";
import { UserProjectAccessSection } from "./UserProjectAccessSection";

const CAN_VIEW_ROLES = requireAction("role.read");

interface UserAccessDrawerProps {
  user: ApplicationUserRecord;
  onClose: () => void;
}

function buildDetailItems(user: ApplicationUserRecord): DefinitionItem[] {
  return [
    { term: "Email", description: user.email || EMPTY_VALUE },
    { term: "Role", description: getAssignedRoleNames(user).join(", ") || EMPTY_VALUE },
    { term: "Subject", description: <span className={styles.mono}>{user.subject}</span> },
    { term: "Last sign-in", description: formatDateTime(user.lastLoginAt) },
    { term: "Created", description: formatDateTime(user.createdAt) },
    ...(user.approvedAt || user.approvedBy
      ? [
          {
            term: "Approved",
            description: [user.approvedBy, user.approvedAt ? formatDateTime(user.approvedAt) : ""]
              .filter(Boolean)
              .join(" · "),
          },
        ]
      : []),
    ...(user.statusReason ? [{ term: "Reason", description: user.statusReason }] : []),
  ];
}

/** A user's details and, for those who may see roles, their project access. */
export function UserAccessDrawer({ user, onClose }: UserAccessDrawerProps) {
  const canViewRoles = useAccess(CAN_VIEW_ROLES) === "granted";

  return (
    <Modal
      variant="drawer"
      title={describeUser(user)}
      subtitle={
        <Badge tone={getStatusTone(user.status)}>
          {formatStatusLabel(user.status) || EMPTY_VALUE}
        </Badge>
      }
      closeLabel="Close user details"
      onClose={onClose}
    >
      <div className={styles.sections}>
        <DefinitionList label="User details" items={buildDetailItems(user)} columns={2} />

        {canViewRoles ? (
          <UserProjectAccessSection user={user} />
        ) : (
          <p className={styles.hint}>You don't have permission to view this user's role access.</p>
        )}
      </div>
    </Modal>
  );
}
