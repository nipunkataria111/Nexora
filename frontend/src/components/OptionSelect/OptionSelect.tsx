import { useCallback, useId, useRef, useState, type KeyboardEvent } from "react";
import { useDismissOnOutsidePointer } from "../../hooks/useDismissOnOutsidePointer";
import { joinClassNames } from "../../utils/joinClassNames";
import { Icon, type IconName } from "../Icon";
import { SearchableSelect } from "../SearchableSelect";
import styles from "./OptionSelect.module.scss";

export interface RichOption {
  value: string;
  label: string;
  /** Secondary line, e.g. "Anthropic · api.anthropic.com". */
  description?: string;
}

interface OptionSelectProps {
  id: string;
  /**
   * `field` is a form control; `compact` is the top-bar switcher with an icon and caption; `chip` is
   * a small switcher inside a toolbar, whose options open upwards.
   */
  variant?: "field" | "compact" | "chip";
  /** `compact` and `chip` only. */
  disabled?: boolean;
  /** Compact only: small caption above the selected value (e.g. "Active project"). */
  caption?: string;
  /** Compact only: icon shown in a tinted box before the text. */
  leadingIcon?: IconName;
  options: readonly RichOption[];
  /** Empty string means nothing selected. */
  value: string;
  placeholder: string;
  emptyMessage: string;
  onValueChange: (value: string) => void;
  /** Needed when no <label> names the control (e.g. the top-bar switcher). */
  "aria-label"?: string;
  "aria-invalid"?: boolean;
  "aria-describedby"?: string;
  "aria-required"?: boolean;
}

/**
 * Select whose options have a primary and secondary line (not possible with a native <select>).
 * As a form field it is a lookup: typing filters the options (`SearchableSelect`). The compact
 * top-bar switcher keeps its button with an icon and caption.
 */
export function OptionSelect(props: OptionSelectProps) {
  if (props.variant === undefined || props.variant === "field") {
    return (
      <SearchableSelect
        id={props.id}
        options={props.options}
        value={props.value}
        placeholder={props.placeholder}
        emptyMessage={props.emptyMessage}
        onValueChange={props.onValueChange}
        aria-label={props["aria-label"]}
        aria-invalid={props["aria-invalid"]}
        aria-describedby={props["aria-describedby"]}
        aria-required={props["aria-required"]}
      />
    );
  }
  return <ButtonSelect {...props} />;
}

/**
 * The compact and chip switchers: a button that opens the options.
 * Keyboard: Enter/Space/ArrowDown opens; ArrowUp/ArrowDown/Home/End move; Enter selects; Escape closes.
 */
function ButtonSelect({
  id,
  variant = "field",
  caption,
  leadingIcon,
  options,
  value,
  placeholder,
  emptyMessage,
  onValueChange,
  disabled,
  ...ariaProps
}: OptionSelectProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const listboxId = useId();
  const [isOpen, setIsOpen] = useState(false);
  const [highlightedIndex, setHighlightedIndex] = useState(0);
  const selectedOption = options.find((option) => option.value === value) ?? null;

  const close = useCallback(() => setIsOpen(false), []);
  useDismissOnOutsidePointer(containerRef, isOpen, close);

  function open() {
    const selectedIndex = options.findIndex((option) => option.value === value);
    setHighlightedIndex(selectedIndex === -1 ? 0 : selectedIndex);
    setIsOpen(true);
  }

  function choose(option: RichOption) {
    onValueChange(option.value);
    setIsOpen(false);
    triggerRef.current?.focus();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    if (!isOpen) {
      if (["Enter", " ", "ArrowDown", "ArrowUp"].includes(event.key)) {
        event.preventDefault();
        open();
      }
      return;
    }
    const lastIndex = options.length - 1;
    const keyActions: Record<string, () => void> = {
      ArrowDown: () => setHighlightedIndex((index) => Math.min(index + 1, lastIndex)),
      ArrowUp: () => setHighlightedIndex((index) => Math.max(index - 1, 0)),
      Home: () => setHighlightedIndex(0),
      End: () => setHighlightedIndex(lastIndex),
      Enter: () => options[highlightedIndex] && choose(options[highlightedIndex]),
      " ": () => options[highlightedIndex] && choose(options[highlightedIndex]),
      Escape: close,
    };
    const keyAction = keyActions[event.key];
    if (keyAction) {
      event.preventDefault();
      keyAction();
    } else if (event.key === "Tab") {
      close();
    }
  }

  const highlightedOptionId =
    isOpen && options[highlightedIndex]
      ? `${listboxId}-${options[highlightedIndex].value}`
      : undefined;

  return (
    <div ref={containerRef} className={styles.container}>
      <button
        ref={triggerRef}
        id={id}
        type="button"
        role="combobox"
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={isOpen}
        aria-controls={listboxId}
        aria-activedescendant={highlightedOptionId}
        className={joinClassNames(
          styles.trigger,
          styles[variant],
          variant === "field" && selectedOption?.description && styles.triggerTall,
        )}
        onClick={() => (isOpen ? close() : open())}
        onKeyDown={handleKeyDown}
        {...ariaProps}
      >
        {leadingIcon && (
          <span className={styles.leadingIconBox}>
            <Icon name={leadingIcon} size="sm" />
          </span>
        )}
        <span className={styles.triggerText}>
          {caption && <span className={styles.caption}>{caption}</span>}
          {selectedOption ? (
            <>
              <span className={styles.primaryLine}>{selectedOption.label}</span>
              {selectedOption.description && (
                <span className={styles.secondaryLine}>{selectedOption.description}</span>
              )}
            </>
          ) : (
            <span className={styles.placeholder}>{placeholder}</span>
          )}
        </span>
        <Icon
          name="chevron-down"
          size={variant === "field" ? "lg" : "md"}
          className={styles.chevron}
        />
      </button>

      {isOpen && !disabled && (
        <ul
          id={listboxId}
          role="listbox"
          aria-labelledby={id}
          className={joinClassNames(styles.listbox, styles[`listbox-${variant}`])}
        >
          {options.length === 0 && <li className={styles.empty}>{emptyMessage}</li>}
          {options.map((option, optionIndex) => (
            // Keyboard selection is handled on the combobox (aria-activedescendant pattern);
            // options themselves are never focused, so pointer handlers are sufficient here.
            // eslint-disable-next-line jsx-a11y/click-events-have-key-events
            <li
              key={option.value}
              id={`${listboxId}-${option.value}`}
              role="option"
              aria-selected={option.value === value}
              className={joinClassNames(
                styles.option,
                optionIndex === highlightedIndex && styles.highlighted,
                option.value === value && styles.selected,
              )}
              onPointerEnter={() => setHighlightedIndex(optionIndex)}
              onPointerDown={(event) => event.preventDefault()}
              onClick={() => choose(option)}
            >
              <span className={styles.primaryLine}>{option.label}</span>
              {option.description && (
                <span className={styles.secondaryLine}>{option.description}</span>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
