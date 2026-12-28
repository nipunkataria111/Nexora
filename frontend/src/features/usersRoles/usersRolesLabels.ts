import type { SelectOption } from "../../components/SelectInput";
import type { ApplicationUserRecord } from "./types";

export const USERS_ROLES_TAB_IDS = ["users", "roles", "permissions"] as const;
export type UsersRolesTabId = (typeof USERS_ROLES_TAB_IDS)[number];

export const TABLE_PAGE_SIZE = 10;

/** Value of the "all" entry in a filter that otherwise lists values found in the data. */
export const ALL_FILTER_VALUE = "all";

/** The name shown for a user: display name, else email, else the backend's subject. */
export function describeUser(
  user: Pick<ApplicationUserRecord, "displayName" | "email" | "subject">,
) {
  return user.displayName || user.email || user.subject;
}

/** Distinct role names across every project the user belongs to, A–Z. */
export function getAssignedRoleNames(user: ApplicationUserRecord): string[] {
  const roleNames = new Set(user.projects.flatMap((project) => project.roleNames));
  if (user.isAdmin) roleNames.add("Administrator");
  return [...roleNames].sort((first, second) => first.localeCompare(second));
}

/**
 * `<option>`s for a filter: "All" first, then each distinct value found in the data. The option
 * keeps the raw value; `formatLabel` only changes what is shown.
 */
export function buildFilterOptions(
  allLabel: string,
  values: readonly string[],
  formatLabel: (value: string) => string = (value) => value,
): SelectOption<string>[] {
  const distinctValues = [...new Set(values.filter(Boolean))].sort((first, second) =>
    first.localeCompare(second),
  );
  return [
    { value: ALL_FILTER_VALUE, label: allLabel },
    ...distinctValues.map((value) => ({ value, label: formatLabel(value) })),
  ];
}

export function compareText(first: string, second: string): number {
  return first.localeCompare(second, undefined, { sensitivity: "base" });
}

/** "1 role", "3 roles". */
export function pluralize(count: number, singular: string, plural = `${singular}s`): string {
  return `${count} ${count === 1 ? singular : plural}`;
}
