import { DefinitionList } from "../../../components/DefinitionList";
import { Modal } from "../../../components/Modal";
import { EMPTY_VALUE } from "../../../utils/formatters";
import { getPermissionCategory, getPermissionLabel } from "../permissionModel";
import type { Permission, Role } from "../types";
import styles from "./PermissionDetailDrawer.module.scss";

interface PermissionDetailDrawerProps {
  permission: Permission;
  /** Roles that grant it, or `null` while the roles aren't available. */
  grantingRoles: readonly Role[] | null;
  onClose: () => void;
}

export function PermissionDetailDrawer({
  permission,
  grantingRoles,
  onClose,
}: PermissionDetailDrawerProps) {
  return (
    <Modal
      variant="drawer"
      title={getPermissionLabel(permission)}
      subtitle={permission.description || undefined}
      closeLabel="Close permission details"
      onClose={onClose}
    >
      <div className={styles.sections}>
        <DefinitionList
          label="Permission details"
          items={[
            { term: "Category", description: getPermissionCategory(permission) },
            {
              term: "Code",
              description: permission.code ? (
                <code className={styles.code}>{permission.code}</code>
              ) : (
                EMPTY_VALUE
              ),
            },
            {
              term: "Identifier",
              description: <code className={styles.code}>{permission.id}</code>,
            },
          ]}
        />
        <section aria-labelledby="permission-roles-heading" className={styles.section}>
          <h3 id="permission-roles-heading" className={styles.sectionTitle}>
            Granted by roles
          </h3>
          {grantingRoles === null ? (
            <p className={styles.hint}>Roles aren't available right now.</p>
          ) : grantingRoles.length === 0 ? (
            <p className={styles.hint}>No role grants this permission.</p>
          ) : (
            <ul className={styles.roles}>
              {grantingRoles.map((role) => (
                <li key={role.id}>{role.name}</li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </Modal>
  );
}
