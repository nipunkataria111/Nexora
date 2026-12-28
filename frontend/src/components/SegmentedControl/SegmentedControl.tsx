import type { KeyboardEvent } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import type { SelectOption } from "../SelectInput";
import styles from "./SegmentedControl.module.scss";

interface SegmentedControlProps<TValue extends string> {
  label: string;
  options: readonly SelectOption<TValue>[];
  value: TValue;
  onValueChange: (value: TValue) => void;
}

/** Radio-group style toggle (e.g. Table / Cards). Arrow keys move the selection. */
export function SegmentedControl<TValue extends string>({
  label,
  options,
  value,
  onValueChange,
}: SegmentedControlProps<TValue>) {
  function handleKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    event.preventDefault();
    const currentIndex = options.findIndex((option) => option.value === value);
    const step = event.key === "ArrowRight" ? 1 : -1;
    const nextOption = options[(currentIndex + step + options.length) % options.length];
    onValueChange(nextOption.value);
    const nextButton = event.currentTarget.parentElement?.querySelector<HTMLButtonElement>(
      `[data-value="${nextOption.value}"]`,
    );
    nextButton?.focus();
  }

  return (
    <div role="radiogroup" aria-label={label} className={styles.group}>
      {options.map((option) => {
        const isSelected = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={isSelected}
            tabIndex={isSelected ? 0 : -1}
            data-value={option.value}
            className={joinClassNames(styles.segment, isSelected && styles.selected)}
            onClick={() => onValueChange(option.value)}
            onKeyDown={handleKeyDown}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
