import type { BreadcrumbItem } from "../../layouts/AppShell/PageHeader";
import { findNavigationItem } from "../../layouts/AppShell/navigation";

const workflowsNavigationItem = findNavigationItem("workflows");

/** "Global Application › Configuration › Workflows" for the list page. */
export const WORKFLOWS_LIST_TRAIL: readonly string[] = workflowsNavigationItem.breadcrumbTrail;

/** Same trail with "Workflows" linking back to the list, for the detail page. */
export const WORKFLOWS_PARENT_TRAIL: readonly BreadcrumbItem[] = [
  ...workflowsNavigationItem.breadcrumbTrail.slice(0, -1),
  { label: workflowsNavigationItem.label, to: workflowsNavigationItem.path },
];
