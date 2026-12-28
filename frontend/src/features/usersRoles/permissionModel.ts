import type { Permission } from "./types";

/** Label for permissions the backend didn't categorise. */
export const UNCATEGORIZED_LABEL = "Uncategorized";

export interface PermissionGroup {
  category: string;
  permissions: Permission[];
}

export function getPermissionCategory(permission: Permission): string {
  return permission.category || UNCATEGORIZED_LABEL;
}

export function getPermissionLabel(permission: Permission): string {
  return permission.name || permission.code || permission.id;
}

function compareText(first: string, second: string): number {
  return first.localeCompare(second, undefined, { sensitivity: "base" });
}

/** Groups by the backend's category (categories A–Z, "Uncategorized" last; entries by name). */
export function groupPermissionsByCategory(permissions: readonly Permission[]): PermissionGroup[] {
  const membersByCategory = new Map<string, Permission[]>();
  permissions.forEach((permission) => {
    const category = getPermissionCategory(permission);
    membersByCategory.set(category, [...(membersByCategory.get(category) ?? []), permission]);
  });
  return [...membersByCategory.entries()]
    .sort(([first], [second]) => {
      if (first === second) return 0;
      if (first === UNCATEGORIZED_LABEL) return 1;
      if (second === UNCATEGORIZED_LABEL) return -1;
      return compareText(first, second);
    })
    .map(([category, members]) => ({
      category,
      permissions: [...members].sort((first, second) =>
        compareText(getPermissionLabel(first), getPermissionLabel(second)),
      ),
    }));
}

export function matchesPermissionSearch(permission: Permission, searchText: string): boolean {
  const query = searchText.trim().toLowerCase();
  if (!query) return true;
  return [permission.name, permission.code, permission.description, permission.category].some(
    (field) => field.toLowerCase().includes(query),
  );
}

export interface ResolvedPermissionRefs {
  resolved: Permission[];
  /** References the catalogue doesn't contain (shown as-is, never dropped silently). */
  unresolved: string[];
}

function indexBy(
  catalogue: readonly Permission[],
  readKey: (permission: Permission) => string,
): Map<string, Permission> {
  const index = new Map<string, Permission>();
  catalogue.forEach((permission) => {
    const key = readKey(permission).toLowerCase();
    if (key && !index.has(key)) index.set(key, permission);
  });
  return index;
}

/**
 * A role lists its permissions as plain strings without saying what they are, so each one is
 * matched against the catalogue by id, then code, then name (case-insensitive).
 */
export function resolvePermissionRefs(
  references: readonly string[],
  catalogue: readonly Permission[],
): ResolvedPermissionRefs {
  const byId = indexBy(catalogue, (permission) => permission.id);
  const byCode = indexBy(catalogue, (permission) => permission.code);
  const byName = indexBy(catalogue, (permission) => permission.name);

  const resolved = new Map<string, Permission>();
  const unresolved: string[] = [];
  references.forEach((reference) => {
    const key = reference.toLowerCase();
    const match = byId.get(key) ?? byCode.get(key) ?? byName.get(key);
    if (match) resolved.set(match.id, match);
    else if (!unresolved.includes(reference)) unresolved.push(reference);
  });
  return { resolved: [...resolved.values()], unresolved };
}
