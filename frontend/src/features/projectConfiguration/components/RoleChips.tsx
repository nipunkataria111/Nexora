import { Badge } from "../../../components/Badge";
import { EMPTY_VALUE } from "../../../utils/formatters";
import { functionalRoleCode } from "../projectLabels";
import type { ProjectSummary } from "../types";
import styles from "./RoleChips.module.scss";

/** The list's "Functional roles" cell shows up to four role chips, then "+N" (Figma 170:4824). */
const MAX_VISIBLE_ROLES = 4;

interface RoleChipsProps {
  roleCounts: ProjectSummary["roleCounts"];
}

/** Roles are backend-defined names, shown in alphabetical order. */
export function RoleChips({ roleCounts }: RoleChipsProps) {
  const filledRoles = Object.keys(roleCounts)
    .filter((role) => roleCounts[role] > 0)
    .sort((first, second) => first.localeCompare(second));
  if (filledRoles.length === 0) return <span className={styles.empty}>{EMPTY_VALUE}</span>;

  const visibleRoles = filledRoles.slice(0, MAX_VISIBLE_ROLES);
  const hiddenRoles = filledRoles.slice(MAX_VISIBLE_ROLES);
  return (
    <ul className={styles.chips} aria-label="Functional roles">
      {visibleRoles.map((role) => (
        <li key={role} title={role}>
          <Badge tone="neutral">{`${functionalRoleCode(role)} ${roleCounts[role]}`}</Badge>
        </li>
      ))}
      {hiddenRoles.length > 0 && (
        <li title={hiddenRoles.map((role) => `${role} ${roleCounts[role]}`).join(", ")}>
          <Badge tone="neutral">{`+${hiddenRoles.length}`}</Badge>
        </li>
      )}
    </ul>
  );
}
