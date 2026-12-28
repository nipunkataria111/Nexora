import type { InputHTMLAttributes } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import { Icon } from "../Icon";
import styles from "./SearchInput.module.scss";

interface SearchInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type"> {
  /** Accessible name — the visible placeholder is not a label. */
  label: string;
}

export function SearchInput({ label, className, ...inputProps }: SearchInputProps) {
  return (
    <div className={joinClassNames(styles.wrapper, className)}>
      <Icon name="search" size="md" className={styles.icon} />
      <input type="search" aria-label={label} className={styles.input} {...inputProps} />
    </div>
  );
}
