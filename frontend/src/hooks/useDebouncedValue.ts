import { useEffect, useState } from "react";

/** Returns `value` after it has stopped changing for `delayMs`. */
export function useDebouncedValue<TValue>(value: TValue, delayMs: number): TValue {
  const [debouncedValue, setDebouncedValue] = useState(value);

  useEffect(() => {
    const debounceTimer = setTimeout(() => setDebouncedValue(value), delayMs);
    return () => clearTimeout(debounceTimer);
  }, [value, delayMs]);

  return debouncedValue;
}
