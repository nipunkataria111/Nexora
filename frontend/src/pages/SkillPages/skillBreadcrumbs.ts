import type { BreadcrumbItem } from "../../layouts/AppShell/PageHeader";
import { findNavigationItem } from "../../layouts/AppShell/navigation";

const skillLibraryNavigationItem = findNavigationItem("skill-library");

/** "Global Application › Skill Library" for the list page. */
export const SKILL_LIBRARY_LIST_TRAIL: readonly string[] =
  skillLibraryNavigationItem.breadcrumbTrail;

/** Same trail with "Skill Library" linking back to the list, for detail and editor pages. */
export const SKILL_LIBRARY_PARENT_TRAIL: readonly BreadcrumbItem[] = [
  ...skillLibraryNavigationItem.breadcrumbTrail.slice(0, -1),
  { label: skillLibraryNavigationItem.label, to: skillLibraryNavigationItem.path },
];
