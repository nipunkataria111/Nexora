import type { BreadcrumbItem } from "../../layouts/AppShell/PageHeader";
import { findNavigationItem } from "../../layouts/AppShell/navigation";

const agentsNavigationItem = findNavigationItem("agents");

/** "Global Application › Configuration › Agents" for the list page. */
export const AGENTS_LIST_TRAIL: readonly string[] = agentsNavigationItem.breadcrumbTrail;

/** Same trail with "Agents" linking back to the list, for nested agent pages. */
export const AGENTS_PARENT_TRAIL: readonly BreadcrumbItem[] = [
  ...agentsNavigationItem.breadcrumbTrail.slice(0, -1),
  { label: agentsNavigationItem.label, to: agentsNavigationItem.path },
];
