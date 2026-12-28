import { PermissionGuard, requireAction } from "../../../authorization";
import { Button } from "../../../components/Button";
import { DefinitionList } from "../../../components/DefinitionList";
import { Modal } from "../../../components/Modal";
import { EMPTY_VALUE, formatDateTime } from "../../../utils/formatters";
import { resolvePermissionRefs } from "../permissionModel";
import { isRoleChangeable } from "../roleAccess";
import type { Permission, Role } from "../types";
import { pluralize } from "../usersRolesLabels";
import { GroupedPermissionList } from "./GroupedPermissionList";
import styles from "./RoleDetailDrawer.module.scss";

const CAN_MANAGE_ROLES = requireAction("role.manage");

interface RoleDetailDrawerProps {
  role: Role;
  catalogue: readonly Permission[];
  onClose: () => void;
  onEdit: (roleId: string) => void;
  onDelete: (roleId: string) => void;
}

export function RoleDetailDrawer({
  role,
  catalogue,
  onClose,
  onEdit,
  onDelete,
}: RoleDetailDrawerProps) {
  const { resolved, unresolved } = resolvePermissionRefs(role.permissionRefs, catalogue);

  return (
    <Modal
      variant="drawer"
      title={role.name}
      subtitle={role.description || undefined}
      closeLabel="Close role details"
      onClose={onClose}
      footerEnd={
        isRoleChangeable(role) && (
          <PermissionGuard requirement={CAN_MANAGE_ROLES}>
            <Button variant="danger" leadingIcon="trash-danger" onClick={() => onDelete(role.id)}>
              Delete
            </Button>
            <Button variant="primary" leadingIcon="pencil-inverse" onClick={() => onEdit(role.id)}>
              Edit
            </Button>
          </PermissionGuard>
        )
      }
    >
      <div className={styles.sections}>
        <DefinitionList
          label="Role details"
          columns={2}
          items={[
            {
              term: "Assigned users",
              description: role.userCount ?? EMPTY_VALUE,
            },
            {
              term: "Permissions",
              description: pluralize(role.permissionRefs.length, "permission"),
            },
            { term: "Created", description: formatDateTime(role.createdAt) },
            { term: "Last updated", description: formatDateTime(role.updatedAt) },
          ]}
        />
        <section aria-labelledby="role-permissions-heading" className={styles.section}>
          <h3 id="role-permissions-heading" className={styles.sectionTitle}>
            Permissions
          </h3>
          <GroupedPermissionList
            permissions={resolved}
            unresolvedRefs={unresolved}
            emptyMessage="This role grants no permissions."
          />
        </section>
      </div>
    </Modal>
  );
}
