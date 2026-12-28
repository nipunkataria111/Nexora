import { getPermissionLabel, groupPermissionsByCategory } from "../permissionModel";
import type { Permission } from "../types";
import { pluralize } from "../usersRolesLabels";
import styles from "./GroupedPermissionList.module.scss";

interface GroupedPermissionListProps {
  permissions: readonly Permission[];
  /** References the catalogue doesn't contain: still listed, so nothing a role grants is hidden. */
  unresolvedRefs?: readonly string[];
  emptyMessage: string;
}

/** Read-only permissions, grouped by the backend's categories. */
export function GroupedPermissionList({
  permissions,
  unresolvedRefs = [],
  emptyMessage,
}: GroupedPermissionListProps) {
  const groups = groupPermissionsByCategory(permissions);
  if (groups.length === 0 && unresolvedRefs.length === 0) {
    return <p className={styles.empty}>{emptyMessage}</p>;
  }

  return (
    <div className={styles.groups}>
      {groups.map((group) => (
        <section key={group.category} aria-label={group.category}>
          <h4 className={styles.category}>
            {group.category}
            <span className={styles.count}>
              {pluralize(group.permissions.length, "permission")}
            </span>
          </h4>
          <ul className={styles.items}>
            {group.permissions.map((permission) => (
              <li key={permission.id} className={styles.item}>
                <span className={styles.name}>{getPermissionLabel(permission)}</span>
                {permission.code && permission.code !== getPermissionLabel(permission) && (
                  <code className={styles.code}>{permission.code}</code>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
      {unresolvedRefs.length > 0 && (
        <section aria-label="Not in the permission catalogue">
          <h4 className={styles.category}>Not in the permission catalogue</h4>
          <ul className={styles.items}>
            {unresolvedRefs.map((reference) => (
              <li key={reference} className={styles.item}>
                <code className={styles.code}>{reference}</code>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
