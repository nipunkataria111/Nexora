import type { BreadcrumbItem } from "../../layouts/AppShell/PageHeader";
import { findNavigationItem } from "../../layouts/AppShell/navigation";

function buildParentTrail(navigationItemId: string): readonly BreadcrumbItem[] {
  const navigationItem = findNavigationItem(navigationItemId);
  return [
    ...navigationItem.breadcrumbTrail.slice(0, -1),
    { label: navigationItem.label, to: navigationItem.path },
  ];
}

/** "Global Application › Configuration › Project Configuration" for the list page. */
export const PROJECT_CONFIGURATION_LIST_TRAIL: readonly string[] =
  findNavigationItem("project-configuration").breadcrumbTrail;

/** Same trail with "Project Configuration" linking back to the list. */
export const PROJECT_CONFIGURATION_PARENT_TRAIL = buildParentTrail("project-configuration");
