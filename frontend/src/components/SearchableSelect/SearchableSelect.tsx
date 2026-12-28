import {
  useCallback,
  useId,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type KeyboardEvent,
} from "react";
import { useDismissOnOutsidePointer } from "../../hooks/useDismissOnOutsidePointer";
import { joinClassNames } from "../../utils/joinClassNames";
import { Icon } from "../Icon";
import type { RichOption } from "../OptionSelect";
import styles from "./SearchableSelect.module.scss";

interface SearchableSelectProps {
  /** Set by FormField; generated when the control is named by `aria-label` instead. */
  id?: string;
  options: readonly RichOption[];
  /** Empty string means nothing selected. */
  value: string;
  placeholder?: string;
  /** Shown in the list when there are no options at all (e.g. still loading, or a load error). */
  emptyMessage?: string;
  /** Shown when options exist but none match the typed text. */
  noMatchesMessage?: string;
  disabled?: boolean;
  onValueChange: (value: string) => void;
  /** Needed when no <label> names the control (e.g. a list filter). */
  "aria-label"?: string;
  "aria-invalid"?: boolean;
  "aria-describedby"?: string;
  "aria-required"?: boolean;
}

const DEFAULT_PLACEHOLDER = "Type to search";
const DEFAULT_EMPTY_MESSAGE = "No options available.";

function matchesQuery(option: RichOption, normalizedQuery: string): boolean {
  return (
    option.label.toLowerCase().includes(normalizedQuery) ||
    option.value.toLowerCase().includes(normalizedQuery) ||
    (option.description?.toLowerCase().includes(normalizedQuery) ?? false)
  );
}

/**
 * Text-filtered single select (WAI-ARIA combobox with list autocomplete). Typing filters the
 * options; only a chosen option changes the value, so free text is never submitted.
 * Keyboard: ArrowDown/ArrowUp move (and open), Enter selects, Escape restores and closes.
 */
export function SearchableSelect({
  id: givenId,
  options,
  value,
  placeholder = DEFAULT_PLACEHOLDER,
  emptyMessage = DEFAULT_EMPTY_MESSAGE,
  noMatchesMessage = "No matches. Try a different search.",
  disabled = false,
  onValueChange,
  ...ariaProps
}: SearchableSelectProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const generatedId = useId();
  const id = givenId ?? generatedId;
  const listboxId = useId();
  const [isOpen, setIsOpen] = useState(false);
  // null while not searching: the input then shows the selected option's label.
  const [query, setQuery] = useState<string | null>(null);
  const [highlightedIndex, setHighlightedIndex] = useState(0);
  const selectedOption = options.find((option) => option.value === value) ?? null;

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

  function open() {
    if (disabled) return;
    const selectedIndex = visibleOptions.findIndex((option) => option.value === value);
    setHighlightedIndex(selectedIndex === -1 ? 0 : selectedIndex);
    setIsOpen(true);
  }

  function choose(option: RichOption) {
    onValueChange(option.value);
    close();
  }

  function handleInputChange(event: ChangeEvent<HTMLInputElement>) {
    setQuery(event.target.value);
    setHighlightedIndex(0);
    setIsOpen(true);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    const lastIndex = visibleOptions.length - 1;
    const keyActions: Record<string, () => void> = {
      ArrowDown: () =>
        isOpen ? setHighlightedIndex((index) => Math.min(index + 1, lastIndex)) : open(),
      ArrowUp: () => (isOpen ? setHighlightedIndex((index) => Math.max(index - 1, 0)) : open()),
      Enter: () => {
        const highlightedOption = visibleOptions[highlightedIndex];
        if (isOpen && highlightedOption) choose(highlightedOption);
      },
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

  const highlightedOption = isOpen ? visibleOptions[highlightedIndex] : undefined;
  const optionId = (option: RichOption) => `${listboxId}-${option.value}`;

  return (
    <div ref={containerRef} className={styles.container}>
      <div className={joinClassNames(styles.field, disabled && styles.disabled)}>
        <span className={styles.inputStack}>
          <input
            id={id}
            type="text"
            role="combobox"
            autoComplete="off"
            aria-autocomplete="list"
            aria-expanded={isOpen}
            aria-controls={listboxId}
            aria-activedescendant={highlightedOption ? optionId(highlightedOption) : undefined}
            className={styles.input}
            placeholder={selectedOption?.label ?? placeholder}
            value={query ?? selectedOption?.label ?? ""}
            disabled={disabled}
            onChange={handleInputChange}
            onClick={() => (isOpen ? close() : open())}
            onKeyDown={handleKeyDown}
            {...ariaProps}
          />
          {/* The chosen option's second line (e.g. a skill's version and summary), while not searching. */}
          {query === null && selectedOption?.description && (
            <span className={styles.selectedDescription}>{selectedOption.description}</span>
          )}
        </span>
        <Icon name="chevron-down" size="lg" className={styles.chevron} />
      </div>

      {isOpen && (
        <ul id={listboxId} role="listbox" aria-labelledby={id} className={styles.listbox}>
          {visibleOptions.length === 0 && (
            <li className={styles.empty}>
              {options.length === 0 ? emptyMessage : noMatchesMessage}
            </li>
          )}
          {visibleOptions.map((option, optionIndex) => (
            // Keyboard selection happens on the input (aria-activedescendant pattern); options
            // are never focused, so pointer handlers are sufficient here.
            // eslint-disable-next-line jsx-a11y/click-events-have-key-events
            <li
              key={option.value}
              id={optionId(option)}
              data-value={option.value}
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
