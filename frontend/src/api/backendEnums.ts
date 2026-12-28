/**
 * Enum-like strings the backend documents only as `string` (project phase and health, member
 * functional role, agent status and scope). Reading is tolerant of casing and separators;
 * writing uses PascalCase, matching the one documented enum (`ProjectStatus`: "Active").
 * TODO(backend): confirm the accepted values (docs/backend-api-gap-analysis.md).
 */

function normalizeEnumText(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9]/g, "");
}

/** "ProductOwner", "product_owner" and "Product Owner" all read as "product_owner". */
export function readBackendEnum<TValue extends string>(
  value: unknown,
  allowedValues: readonly TValue[],
): TValue | null {
  if (typeof value !== "string" || !value.trim()) return null;
  const normalizedValue = normalizeEnumText(value);
  return (
    allowedValues.find((candidate) => normalizeEnumText(candidate) === normalizedValue) ?? null
  );
}

/** "product_owner" → "ProductOwner". */
export function toBackendEnum(value: string): string {
  return value
    .split(/[_\s-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join("");
}
