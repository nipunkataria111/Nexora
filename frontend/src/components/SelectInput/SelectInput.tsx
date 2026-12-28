import { SearchableSelect } from "../SearchableSelect";

export interface SelectOption<TValue extends string> {
  value: TValue;
  label: string;
}

interface SelectInputProps<TValue extends string> {
  options: readonly SelectOption<TValue>[];
  value: TValue;
  onValueChange: (value: TValue) => void;
  /** Set by FormField; a filter without a <label> gets a generated one and an `aria-label`. */
  id?: string;
  disabled?: boolean;
  placeholder?: string;
  "aria-label"?: string;
  "aria-invalid"?: boolean;
  "aria-describedby"?: string;
  "aria-required"?: boolean;
}

/**
 * A single select of plain options. Every dropdown is a lookup: typing filters the options, and
 * only a listed option can be chosen.
 */
export function SelectInput<TValue extends string>({
  options,
  value,
  onValueChange,
  ...fieldProps
}: SelectInputProps<TValue>) {
  return (
    <SearchableSelect
      options={options}
      value={value}
      onValueChange={(chosenValue) => {
        const chosenOption = options.find((option) => option.value === chosenValue);
        if (chosenOption) onValueChange(chosenOption.value);
      }}
      {...fieldProps}
    />
  );
}
