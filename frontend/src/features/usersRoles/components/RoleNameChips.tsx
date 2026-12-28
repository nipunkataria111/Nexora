import { Badge } from "../../../components/Badge";
import styles from "./RoleNameChips.module.scss";

const MAX_VISIBLE_CHIPS = 3;

interface RoleNameChipsProps {
  roleNames: readonly string[];
  /** Shown when there are none. */
  emptyLabel: string;
  label: string;
}

/** Role names as chips, the first few then "+N" (the full list is in the tooltip). */
export function RoleNameChips({ roleNames, emptyLabel, label }: RoleNameChipsProps) {
  if (roleNames.length === 0) return <span className={styles.empty}>{emptyLabel}</span>;

  const visibleNames = roleNames.slice(0, MAX_VISIBLE_CHIPS);
  const hiddenNames = roleNames.slice(MAX_VISIBLE_CHIPS);
  return (
    <ul className={styles.chips} aria-label={label}>
      {visibleNames.map((roleName) => (
        <li key={roleName}>
          <Badge tone="info">{roleName}</Badge>
        </li>
      ))}
      {hiddenNames.length > 0 && (
        <li title={hiddenNames.join(", ")}>
          <Badge tone="neutral">{`+${hiddenNames.length}`}</Badge>
        </li>
      )}
    </ul>
  );
}
