import type { BadgeTone } from "../../components/Badge";
import type { SelectOption } from "../../components/SelectInput";
import type { SkillCategory, SkillOutputFormat, SkillStatus } from "./types";

export const SKILL_STATUS_DISPLAY: Record<SkillStatus, { label: string; tone: BadgeTone }> = {
  active: { label: "Active", tone: "success" },
  draft: { label: "Draft", tone: "warning" },
  inactive: { label: "Inactive", tone: "neutral" },
};

export const ALL_FILTER_VALUE = "all";

export const STATUS_FILTER_OPTIONS: readonly SelectOption<string>[] = [
  { value: ALL_FILTER_VALUE, label: "All" },
  { value: "active", label: "Active" },
  { value: "draft", label: "Draft" },
  { value: "inactive", label: "Inactive" },
];

export const SKILL_CATEGORY_LABELS: Record<SkillCategory, string> = {
  analysis: "Analysis",
  generation: "Generation",
  testing: "Testing",
  documentation: "Documentation",
};

/** "—" when the skill has no (known) category. */
export function describeSkillCategory(category: SkillCategory | null): string {
  return category ? SKILL_CATEGORY_LABELS[category] : "—";
}

/** An active skill can be deactivated; any other status (draft, inactive, none) activates. */
export function nextToggleStatus(status: SkillStatus | null): SkillStatus {
  return status === "active" ? "inactive" : "active";
}

export function describeStatusToggle(status: SkillStatus | null): "Activate" | "Deactivate" {
  return status === "active" ? "Deactivate" : "Activate";
}

export const CATEGORY_OPTIONS: readonly SelectOption<SkillCategory>[] = (
  Object.keys(SKILL_CATEGORY_LABELS) as SkillCategory[]
).map((category) => ({ value: category, label: SKILL_CATEGORY_LABELS[category] }));

export const SKILL_OUTPUT_FORMAT_LABELS: Record<SkillOutputFormat, string> = {
  markdown: "Markdown",
  json: "JSON",
  text: "Plain text",
};

/** Files the Add Skill upload accepts (Figma 40:12936). */
export const UPLOADABLE_SKILL_EXTENSIONS = [".md", ".py", ".json", ".txt", ".zip"] as const;
