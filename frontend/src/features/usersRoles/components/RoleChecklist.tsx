import { Checkbox } from "../../../components/Checkbox";
import type { Role } from "../types";
import styles from "./UserAccessDrawer.module.scss";

interface RoleChecklistProps {
  legend: string;
  roles: readonly Role[];
  selectedRoleIds: readonly string[];
  disabled: boolean;
  emptyMessage: string;
  onChange: (roleIds: string[]) => void;
}

/** Pick one or several roles. Roles already held (or otherwise unavailable) are not offered. */
export function RoleChecklist({
  legend,
  roles,
  selectedRoleIds,
  disabled,
  emptyMessage,
  onChange,
}: RoleChecklistProps) {
  if (roles.length === 0) return <p className={styles.hint}>{emptyMessage}</p>;

  return (
    <fieldset className={styles.checklist}>
      <legend className={styles.checklistLegend}>{legend}</legend>
      {roles.map((role) => (
        <Checkbox
          key={role.id}
          label={role.name}
          description={role.description || undefined}
          checked={selectedRoleIds.includes(role.id)}
          disabled={disabled}
          onCheckedChange={(isChecked) =>
            onChange(
              isChecked
                ? [...selectedRoleIds, role.id]
                : selectedRoleIds.filter((roleId) => roleId !== role.id),
            )
          }
        />
      ))}
    </fieldset>
  );
}
