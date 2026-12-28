import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { useDismissOnOutsidePointer } from "../../hooks/useDismissOnOutsidePointer";
import { joinClassNames } from "../../utils/joinClassNames";
import { Icon } from "../Icon";
import type { RichOption } from "../OptionSelect";
import selectStyles from "../SearchableSelect/SearchableSelect.module.scss";
import styles from "./MultiSelect.module.scss";

interface MultiSelectProps {
  /** Set by FormField; generated when the control is named by `aria-label` instead. */
  id?: string;
  options: readonly RichOption[];
  values: readonly string[];
  placeholder?: string;
  /** Shown in the list when there are no options at all (e.g. still loading, or a load error). */
  emptyMessage?: string;
  disabled?: boolean;
  onValuesChange: (values: string[]) => void;
  "aria-label"?: string;
  "aria-invalid"?: boolean;
  "aria-describedby"?: string;
  "aria-required"?: boolean;
}

function matchesQuery(option: RichOption, normalizedQuery: string): boolean {
  return (
    option.label.toLowerCase().includes(normalizedQuery) ||
    (option.description?.toLowerCase().includes(normalizedQuery) ?? false)
  );
}

/**
 * `SearchableSelect` for several choices: the list stays open while options are ticked, and the
 * field shows what is chosen. Keyboard: ArrowDown/ArrowUp move (and open), Enter ticks or unticks,
 * Escape closes the list (and only the list, inside a dialog).
 */
export function MultiSelect({
  id: givenId,
  options,
  values,
  placeholder = "Type to search",
  emptyMessage = "No options available.",
  disabled = false,
  onValuesChange,
  ...ariaProps
}: MultiSelectProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const listboxRef = useRef<HTMLUListElement>(null);
  const generatedId = useId();
  const id = givenId ?? generatedId;
  const listboxId = useId();
  const [isOpen, setIsOpen] = useState(false);
  // null while not searching: the input then shows the chosen labels.
  const [query, setQuery] = useState<string | null>(null);
  const [highlightedIndex, setHighlightedIndex] = useState(0);
  const chosenLabels = options
    .filter((option) => values.includes(option.value))
    .map((option) => option.label)
    .join(", ");

  const visibleOptions = useMemo(() => {
    const normalizedQuery = (query ?? "").trim().toLowerCase();
    return normalizedQuery
      ? options.filter((option) => matchesQuery(option, normalizedQuery))
      : options;
  }, [options, query]);

  const close = useCallback(() => {
    setIsOpen(false);
    setQuery(null);
  }, []);
  useDismissOnOutsidePointer(containerRef, isOpen, close);

  // At the foot of a scrolling dialog the list would open out of sight.
  useEffect(() => {
    if (isOpen) listboxRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [isOpen]);

  function open() {
    if (disabled) return;
    setHighlightedIndex(0);
    setIsOpen(true);
  }

  function toggle(option: RichOption) {
    onValuesChange(
      values.includes(option.value)
        ? values.filter((value) => value !== option.value)
        : [...values, option.value],
    );
    setQuery(null);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Tab") {
      close();
      return;
    }
    if (event.key === "Escape") {
      if (!isOpen) return;
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    const lastIndex = visibleOptions.length - 1;
    const keyActions: Record<string, () => void> = {
      ArrowDown: () =>
        isOpen ? setHighlightedIndex((index) => Math.min(index + 1, lastIndex)) : open(),
      ArrowUp: () => (isOpen ? setHighlightedIndex((index) => Math.max(index - 1, 0)) : open()),
      Enter: () => {
        const highlightedOption = visibleOptions[highlightedIndex];
        if (isOpen && highlightedOption) toggle(highlightedOption);
        else open();
      },
    };
    const keyAction = keyActions[event.key];
    if (keyAction) {
      event.preventDefault();
      keyAction();
    }
  }

  const highlightedOption = isOpen ? visibleOptions[highlightedIndex] : undefined;
  const optionId = (option: RichOption) => `${listboxId}-${option.value}`;

  return (
    <div ref={containerRef} className={selectStyles.container}>
      <div className={joinClassNames(selectStyles.field, disabled && selectStyles.disabled)}>
        <span className={selectStyles.inputStack}>
          <input
            id={id}
            type="text"
            role="combobox"
            autoComplete="off"
            aria-autocomplete="list"
            aria-expanded={isOpen}
            aria-controls={listboxId}
            aria-activedescendant={highlightedOption ? optionId(highlightedOption) : undefined}
            className={joinClassNames(selectStyles.input, styles.input)}
            placeholder={chosenLabels || placeholder}
            title={chosenLabels || undefined}
            // Closed, the field reads what is chosen; open, it is the search box.
            value={isOpen ? (query ?? "") : chosenLabels}
            disabled={disabled}
            onChange={(event) => {
              setQuery(event.target.value);
              setHighlightedIndex(0);
              setIsOpen(true);
            }}
            onClick={() => (isOpen ? close() : open())}
            onKeyDown={handleKeyDown}
            {...ariaProps}
          />
        </span>
        <Icon name="chevron-down" size="lg" className={selectStyles.chevron} />
      </div>

      {isOpen && (
        <ul
          ref={listboxRef}
          id={listboxId}
          role="listbox"
          aria-multiselectable="true"
          aria-labelledby={id}
          className={selectStyles.listbox}
        >
          {visibleOptions.length === 0 && (
            <li className={selectStyles.empty}>
              {options.length === 0 ? emptyMessage : "No matches. Try a different search."}
            </li>
          )}
          {visibleOptions.map((option, optionIndex) => {
            const isChosen = values.includes(option.value);
            return (
              // Keyboard selection happens on the input (aria-activedescendant pattern).
              // eslint-disable-next-line jsx-a11y/click-events-have-key-events
              <li
                key={option.value}
                id={optionId(option)}
                data-value={option.value}
                role="option"
                aria-selected={isChosen}
                className={joinClassNames(
                  styles.option,
                  optionIndex === highlightedIndex && selectStyles.highlighted,
                )}
                onPointerEnter={() => setHighlightedIndex(optionIndex)}
                onPointerDown={(event) => event.preventDefault()}
                onClick={() => toggle(option)}
              >
                <span
                  className={joinClassNames(styles.box, isChosen && styles.checked)}
                  aria-hidden="true"
                >
                  {isChosen && <Icon name="check" size="sm" />}
                </span>
                <span className={styles.text}>
                  <span className={selectStyles.primaryLine}>{option.label}</span>
                  {option.description && (
                    <span className={selectStyles.secondaryLine}>{option.description}</span>
                  )}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
