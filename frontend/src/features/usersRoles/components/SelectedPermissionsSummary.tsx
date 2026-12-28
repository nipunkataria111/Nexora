import { Badge } from "../../../components/Badge";
import { groupPermissionsByCategory } from "../permissionModel";
import type { Permission } from "../types";
import styles from "./PermissionPicker.module.scss";

interface SelectedPermissionsSummaryProps {
  selected: readonly Permission[];
  totalCount: number;
}

/** "12 of 40 permissions selected" plus how many come from each category. */
export function SelectedPermissionsSummary({
  selected,
  totalCount,
}: SelectedPermissionsSummaryProps) {
  const groups = groupPermissionsByCategory(selected);
  return (
    <div className={styles.summary} aria-live="polite">
      <p className={styles.summaryText}>
        {`${selected.length} of ${totalCount} permissions selected`}
      </p>
      {groups.length > 0 && (
        <ul className={styles.summaryChips} aria-label="Selected permissions by category">
          {groups.map((group) => (
            <li key={group.category}>
              <Badge tone="info">{`${group.category} · ${group.permissions.length}`}</Badge>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
