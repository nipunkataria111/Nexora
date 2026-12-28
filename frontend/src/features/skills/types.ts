export const SKILL_STATUSES = ["active", "draft", "inactive"] as const;
export type SkillStatus = (typeof SKILL_STATUSES)[number];

export const SKILL_CATEGORIES = ["analysis", "generation", "testing", "documentation"] as const;
export type SkillCategory = (typeof SKILL_CATEGORIES)[number];

export const SKILL_OUTPUT_FORMATS = ["markdown", "json", "text"] as const;
export type SkillOutputFormat = (typeof SKILL_OUTPUT_FORMATS)[number];

export interface SkillFile {
  id: string;
  name: string;
  content: string;
  /** The entry-point SKILL.md can't be renamed or deleted. */
  isLocked: boolean;
}

/**
 * The backend's `SkillResponse` is the SKILL.md (`body`) plus metadata. The name comes from the
 * SKILL.md front matter (the backend has no name field); see docs/backend-api-gap-analysis.md §3.5.
 */
export interface SkillSummary {
  id: string;
  name: string;
  version: string;
  /** null ("—") when the backend sends none, or a value the UI doesn't know. */
  status: SkillStatus | null;
  description: string;
  /** null ("—") when the backend sends none, or a value the UI doesn't know. */
  category: SkillCategory | null;
  outputFormat: SkillOutputFormat;
  /** Ships scripts alongside SKILL.md (the list's "Code" tag; backend `hasCode`). */
  usesCode: boolean;
  /** ISO timestamp, or "" when missing. */
  updatedAt: string;
}

/** Backend fields the designs don't show; kept so a save sends them back unchanged. */
export interface SkillBackendFields {
  reviewed: boolean;
  requiredTools: string[];
  conflicts: string[];
  provenance: string;
  /** Names of the uploaded documents. */
  documents: string[];
  /** Calls to `requiredTools` (tool ids) pause the run until a person approves them. */
  requiresApproval: boolean;
}

export interface SkillDetail extends SkillSummary {
  files: SkillFile[];
  backendFields: SkillBackendFields;
}

export const SKILL_ENTRY_FILE_NAME = "SKILL.md";

export type SkillCreationMethod = "upload" | "manual";

export interface CreateSkillFormValues {
  name: string;
  description: string;
  creationMethod: SkillCreationMethod;
}

/** Editable settings on the Skill Editor (files are edited separately). */
export interface SkillSettingsValues {
  name: string;
  category: SkillCategory | null;
  description: string;
}
