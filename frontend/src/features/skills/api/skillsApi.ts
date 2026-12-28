import { apiRequest } from "../../../api/apiClient";
import { fetchAllItems } from "../../../api/pagination";
import { toLibrarySkillId } from "../../../api/skillIds";
import { fetchVersioned, updateVersioned } from "../../../api/versioned";
import { readBackendEnum, toBackendEnum } from "../../../api/backendEnums";
import { AppError } from "../../../errors";
import { asArray, asBoolean, asString, isObject } from "../../../utils/guards";
import { readSkillFrontMatter, setSkillFrontMatter } from "../markdown/skillMarkdown";
import {
  SKILL_CATEGORIES,
  SKILL_ENTRY_FILE_NAME,
  SKILL_STATUSES,
  type CreateSkillFormValues,
  type SkillDetail,
  type SkillFile,
  type SkillSettingsValues,
  type SkillStatus,
  type SkillSummary,
} from "../types";

/**
 * The Skill Library is global (`/skills`), not per project. A backend skill is one SKILL.md
 * (`body`) plus uploaded documents, with its own `name` (also written to the SKILL.md front
 * matter). See docs/backend-api-gap-analysis.md §3.5.
 */
const COLLECTION_PATH = "/skills";

function skillPath(skillId: string, suffix = ""): string {
  return `${COLLECTION_PATH}/${encodeURIComponent(skillId)}${suffix}`;
}

/** Version given to a new skill; publishing bumps the last number. */
export const INITIAL_SKILL_VERSION = "0.1.0";

/** Files that make a skill "ship code" (the list's Code tag). */
const CODE_FILE_EXTENSIONS = [".py", ".js", ".ts", ".sh"] as const;

function requireRecord(payload: unknown, resourceName = "skill"): Record<string, unknown> {
  if (!isObject(payload) || !asString(payload.id)) {
    throw new AppError("UNKNOWN_ERROR", `Received an invalid ${resourceName} from the server.`);
  }
  return payload;
}

function readStringList(value: unknown): string[] {
  return asArray(value)
    .map((item) => asString(item))
    .filter(Boolean);
}

/** `SkillResponse` → summary. Name and description fall back to the SKILL.md front matter. */
export function normalizeSkillSummary(payload: unknown): SkillSummary {
  const record = requireRecord(payload);
  const body = asString(record.body);
  const id = asString(record.id);
  return {
    id,
    // Older skills have no `name`; the id is the last resort.
    name: asString(record.name).trim() || readSkillFrontMatter(body, "name") || id,
    version: asString(record.version),
    status: readBackendEnum(record.status, SKILL_STATUSES),
    description: asString(record.description) || readSkillFrontMatter(body, "description"),
    category: readBackendEnum(record.category, SKILL_CATEGORIES),
    outputFormat: "markdown",
    usesCode: asBoolean(record.hasCode),
    updatedAt: asString(record.updatedAt),
  };
}

export function normalizeSkillDetail(payload: unknown): SkillDetail {
  const record = requireRecord(payload);
  const skillId = asString(record.id);
  return {
    ...normalizeSkillSummary(record),
    // The SKILL.md is the editable entry file; uploaded documents are listed by name only.
    files: [
      {
        id: `${skillId}-entry`,
        name: SKILL_ENTRY_FILE_NAME,
        content: asString(record.body),
        isLocked: true,
      },
    ],
    backendFields: {
      reviewed: asBoolean(record.reviewed),
      requiredTools: readStringList(record.requiredTools),
      conflicts: readStringList(record.conflicts),
      provenance: asString(record.provenance),
      documents: readStringList(record.document),
      requiresApproval: asBoolean(record.requiresApproval),
    },
  };
}

/** "0.1.0" → "0.1.1"; "v3" → "v4"; anything else gets ".1" appended. */
export function bumpSkillVersion(version: string): string {
  const match = /^(.*?)(\d+)$/.exec(version.trim());
  if (!match) return version.trim() ? `${version.trim()}.1` : INITIAL_SKILL_VERSION;
  return `${match[1]}${Number(match[2]) + 1}`;
}

function readEntryFileContent(files: readonly Pick<SkillFile, "name" | "content">[]): string {
  return files.find((file) => file.name === SKILL_ENTRY_FILE_NAME)?.content ?? "";
}

function isCodeFile(fileName: string): boolean {
  const lowerCaseName = fileName.toLowerCase();
  return CODE_FILE_EXTENSIONS.some((extension) => lowerCaseName.endsWith(extension));
}

function buildStarterSkillMarkdown(name: string, description: string): string {
  return setSkillFrontMatter(`\n# ${name}\n\n## Instructions\n`, { name, description });
}

/** The file name is passed to `append` so every FormData implementation keeps it. */
function appendFile(
  formData: FormData,
  fieldName: string,
  file: Pick<SkillFile, "name" | "content">,
): void {
  formData.append(fieldName, new Blob([file.content]), file.name);
}

/**
 * Create and duplicate document no response body. When none comes back, the new skill is the one
 * in a fresh list that wasn't known before (the most recently updated, if several).
 */
async function resolveNewSkill(
  payload: unknown,
  knownSkillIds: readonly string[],
): Promise<SkillDetail> {
  if (isObject(payload) && asString(payload.id)) return normalizeSkillDetail(payload);
  const knownIds = new Set(knownSkillIds);
  const [newestSkill] = (await fetchAllItems(COLLECTION_PATH))
    .filter((candidate) => isObject(candidate) && !knownIds.has(asString(candidate.id)))
    .map(normalizeSkillDetail)
    .sort((first, second) => second.updatedAt.localeCompare(first.updatedAt));
  if (!newestSkill) {
    throw new AppError(
      "UNKNOWN_ERROR",
      "The skill was saved but couldn't be opened. Refresh the Skill Library.",
    );
  }
  return newestSkill;
}

export async function fetchSkills(): Promise<SkillSummary[]> {
  return (await fetchAllItems(COLLECTION_PATH)).map(normalizeSkillSummary);
}

export async function fetchSkillDetail(skillId: string): Promise<SkillDetail> {
  return normalizeSkillDetail(await apiRequest(skillPath(skillId)));
}

/**
 * `POST /skills` (multipart). An uploaded .md becomes the SKILL.md body; any other uploaded file
 * is sent as a document. The backend assigns the id.
 */
export function buildCreateSkillFormData(
  formValues: CreateSkillFormValues,
  uploadedFiles: readonly Pick<SkillFile, "name" | "content">[],
): FormData {
  const name = formValues.name.trim();
  const description = formValues.description.trim();
  const uploadedMarkdown = uploadedFiles.find((file) => file.name.toLowerCase().endsWith(".md"));
  const documents = uploadedFiles.filter((file) => file !== uploadedMarkdown);
  const formData = new FormData();
  formData.append(
    "Body",
    uploadedMarkdown
      ? setSkillFrontMatter(uploadedMarkdown.content, { name, description })
      : buildStarterSkillMarkdown(name, description),
  );
  formData.append("Name", name);
  formData.append("Version", INITIAL_SKILL_VERSION);
  formData.append("Description", description);
  formData.append("Status", toBackendEnum("draft"));
  formData.append("Reviewed", "false");
  formData.append("HasCode", String(documents.some((file) => isCodeFile(file.name))));
  formData.append("Provenance", formValues.creationMethod === "upload" ? "upload" : "manual");
  documents.forEach((file) => appendFile(formData, "documents", file));
  return formData;
}

export async function createSkill(
  formValues: CreateSkillFormValues,
  uploadedFiles: readonly Pick<SkillFile, "name" | "content">[],
  knownSkillIds: readonly string[],
): Promise<SkillDetail> {
  const payload = await apiRequest(COLLECTION_PATH, {
    method: "POST",
    body: buildCreateSkillFormData(formValues, uploadedFiles),
  });
  return resolveNewSkill(payload, knownSkillIds);
}

/**
 * `PATCH /skills/{id}`: name, description, category, status and the SKILL.md (`body`); the backend
 * accepts no other field and numbers versions itself. Name and description also go into the
 * SKILL.md front matter. Publishing activates the skill. The status is sent only when it changes,
 * because a skill can't be set back to draft.
 */
export function buildSkillUpdatePayload(
  existingSkill: SkillDetail,
  settings: SkillSettingsValues,
  files: readonly SkillFile[],
  publish: boolean,
) {
  const name = settings.name.trim();
  const description = settings.description.trim();
  const body = setSkillFrontMatter(readEntryFileContent(files), { name, description });
  return {
    body,
    name,
    description,
    ...(settings.category ? { category: toBackendEnum(settings.category) } : {}),
    ...(publish && existingSkill.status !== "active" ? { status: "active" } : {}),
  };
}

export async function saveSkill(
  existingSkill: SkillDetail,
  settings: SkillSettingsValues,
  files: readonly SkillFile[],
  publish: boolean,
): Promise<SkillDetail> {
  await updateVersioned(
    skillPath(existingSkill.id),
    buildSkillUpdatePayload(existingSkill, settings, files, publish),
  );
  // The update's reply leaves out the SKILL.md, so the saved skill is read again.
  return fetchSkillDetail(existingSkill.id);
}

export async function changeSkillStatus(
  skillId: string,
  status: SkillStatus,
): Promise<SkillDetail> {
  const { record, version } = await fetchVersioned(skillPath(skillId));
  if (asString(record.status).toLowerCase() !== status) {
    await updateVersioned(skillPath(skillId), { status }, { version });
  }
  return fetchSkillDetail(skillId);
}

/** A name for a copy that no library skill has yet. */
export function nameSkillCopy(name: string, existingNames: readonly string[]): string {
  const taken = new Set(existingNames.map((existing) => existing.toLowerCase()));
  for (let copyNumber = 1; ; copyNumber += 1) {
    const suffix = copyNumber === 1 ? " (copy)" : ` (copy ${copyNumber})`;
    const candidate = `${name.slice(0, 120 - suffix.length)}${suffix}`;
    if (!taken.has(candidate.toLowerCase())) return candidate;
  }
}

/** `POST /skills/{id}/duplicate` takes the copy's name and answers without the SKILL.md. */
export async function duplicateSkill(
  skillId: string,
  knownSkillIds: readonly string[],
): Promise<SkillDetail> {
  const skills = await fetchSkills();
  const source = skills.find((skill) => skill.id === skillId);
  const name = nameSkillCopy(
    source?.name ?? (await fetchSkillDetail(skillId)).name,
    skills.map((skill) => skill.name),
  );
  const payload = await apiRequest(skillPath(skillId, "/duplicate"), {
    method: "POST",
    body: { name },
  });
  if (isObject(payload) && asString(payload.id)) {
    return fetchSkillDetail(toLibrarySkillId(asString(payload.id)));
  }
  return resolveNewSkill(payload, knownSkillIds);
}

/** `POST /skills/{id}/test` runs the saved skill. The result isn't documented: shown as text. */
export async function testSkill(skillId: string): Promise<string> {
  const payload = await apiRequest(skillPath(skillId, "/test"), { method: "POST" });
  if (typeof payload === "string") return payload;
  if (isObject(payload)) {
    const output = asString(payload.output) || asString(payload.result);
    if (output) return output;
  }
  return payload === null
    ? "The test ran. The backend returned no output."
    : `\`\`\`json\n${JSON.stringify(payload, null, 2)}\n\`\`\``;
}

export async function deleteSkill(skillId: string): Promise<void> {
  await apiRequest(skillPath(skillId), { method: "DELETE" });
}
