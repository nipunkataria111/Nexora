import type { ReactNode } from "react";
import { useNavigate } from "react-router";
import { Button } from "../../../components/Button";
import { Checkbox } from "../../../components/Checkbox";
import styles from "./AssociationList.module.scss";

export interface AssociationItem {
  id: string;
  title: string;
  /** Badge shown inline after the title (e.g. an agent's status). */
  titleAdornment?: ReactNode;
  subtitle: string;
  /** Right-aligned status badge(s). */
  trailing?: ReactNode;
  /** Where "Open" goes; omitted when the item has no page. */
  openPath?: string;
}

interface AssociationListProps {
  label: string;
  items: readonly AssociationItem[];
  emptyMessage: string;
}

/** Bordered list of linked records with an "Open" action button, like the project list's actions. */
export function AssociationList({ label, items, emptyMessage }: AssociationListProps) {
  const navigate = useNavigate();
  if (items.length === 0) return <p className={styles.empty}>{emptyMessage}</p>;

  return (
    <ul className={styles.list} aria-label={label}>
      {items.map((item) => (
        <li key={item.id} className={styles.row}>
          <div className={styles.text}>
            <p className={styles.titleLine}>
              <span className={styles.title}>{item.title}</span>
              {item.titleAdornment}
            </p>
            <p className={styles.subtitle}>{item.subtitle}</p>
          </div>
          <div className={styles.trailing}>
            {item.openPath && (
              <Button
                size="sm"
                leadingIcon="external-link"
                aria-label={`Open ${item.title}`}
                onClick={() => {
                  if (item.openPath) void navigate(item.openPath);
                }}
              >
                Open
              </Button>
            )}
            {item.trailing}
          </div>
        </li>
      ))}
    </ul>
  );
}

interface SelectableListProps {
  label: string;
  items: ReadonlyArray<Pick<AssociationItem, "id" | "title" | "subtitle" | "titleAdornment">>;
  selectedIds: ReadonlySet<string>;
  onToggle: (itemId: string, isSelected: boolean) => void;
  emptyMessage: string;
}

/** Edit mode of an association list: the same rows with a checkbox each. */
export function SelectableList({
  label,
  items,
  selectedIds,
  onToggle,
  emptyMessage,
}: SelectableListProps) {
  if (items.length === 0) return <p className={styles.empty}>{emptyMessage}</p>;

  return (
    <ul className={styles.list} aria-label={label}>
      {items.map((item) => (
        <li key={item.id} className={styles.row}>
          <Checkbox
            label={
              <span className={styles.titleLine}>
                <span className={styles.title}>{item.title}</span>
                {item.titleAdornment}
              </span>
            }
            description={item.subtitle}
            checked={selectedIds.has(item.id)}
            onCheckedChange={(isSelected) => onToggle(item.id, isSelected)}
          />
        </li>
      ))}
    </ul>
  );
}
