import type { InputHTMLAttributes, ReactNode } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import styles from "./Checkbox.module.scss";

interface CheckboxProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "onChange"> {
  label: ReactNode;
  /** Optional second line under the label. */
  description?: ReactNode;
  onCheckedChange: (isChecked: boolean) => void;
}

/** Native checkbox (keyboard + screen reader support for free) with the design's 16px box. */
export function Checkbox({
  label,
  description,
  onCheckedChange,
  className,
  ...inputProps
}: CheckboxProps) {
  return (
    <label className={joinClassNames(styles.checkbox, className)}>
      <input
        type="checkbox"
        className={styles.box}
        onChange={(event) => onCheckedChange(event.target.checked)}
        {...inputProps}
      />
      <span className={styles.text}>
        <span className={styles.label}>{label}</span>
        {description && <span className={styles.description}>{description}</span>}
      </span>
    </label>
  );
}
