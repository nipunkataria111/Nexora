import { describe, expect, it } from "vitest";
import {
  bumpSkillVersion,
  buildCreateSkillFormData,
  buildSkillCopyPayload,
  buildSkillUpdatePayload,
  normalizeSkillDetail,
  normalizeSkillSummary,
} from "./skillsApi";

const BODY = "---\nname: PRD Analysis\ndescription: Reads PRDs.\n---\n# PRD Analysis\n";

describe("skill normalization", () => {
  it("reads the name and description from the SKILL.md front matter when nothing else is sent", () => {
    expect(normalizeSkillSummary({ id: "skill-prd", version: "v2.4", body: BODY })).toEqual({
      id: "skill-prd",
      name: "PRD Analysis",
      version: "v2.4",
      status: null,
      description: "Reads PRDs.",
      category: null,
      outputFormat: "markdown",
      usesCode: false,
      updatedAt: "",
    });
  });

  it("reads status, category, description, timestamp and the Code tag from the response", () => {
    expect(
      normalizeSkillSummary({
        id: "skill-prd",
        body: BODY,
        description: "Stored description.",
        status: "Active",
        category: "Analysis",
        updatedAt: "2026-10-08T10:00:00Z",
        hasCode: true,
      }),
    ).toMatchObject({
      description: "Stored description.",
      status: "active",
      category: "analysis",
      updatedAt: "2026-10-08T10:00:00Z",
      usesCode: true,
    });
  });

  it("leaves unknown statuses and categories blank", () => {
    expect(
      normalizeSkillSummary({ id: "skill-x", body: BODY, status: "Archived", category: "Misc" }),
    ).toMatchObject({ status: null, category: null });
  });

  it("uses the backend's name field before the SKILL.md front matter", () => {
    expect(normalizeSkillSummary({ id: "skill-x", name: " Risk Scoring ", body: BODY }).name).toBe(
      "Risk Scoring",
    );
  });

  it("falls back to the id when the SKILL.md has no name", () => {
    expect(normalizeSkillSummary({ id: "skill-x", body: "# No front matter" }).name).toBe(
      "skill-x",
    );
  });

  it("rejects payloads without an id", () => {
    expect(() => normalizeSkillSummary({ body: BODY })).toThrow(
      "Received an invalid skill from the server.",
    );
  });

  it("shows the body as a locked SKILL.md and keeps backend-only fields", () => {
    const detail = normalizeSkillDetail({
      id: "skill-prd",
      body: BODY,
      reviewed: true,
      requiredTools: ["jira", 7, ""],
      conflicts: [],
      provenance: "upload",
      document: ["spec.pdf", ""],
    });
    expect(detail.files).toEqual([
      { id: "skill-prd-entry", name: "SKILL.md", content: BODY, isLocked: true },
    ]);
    expect(detail.backendFields).toEqual({
      reviewed: true,
      requiredTools: ["jira"],
      conflicts: [],
      provenance: "upload",
      documents: ["spec.pdf"],
      requiresApproval: false,
    });
  });
});

describe("bumpSkillVersion", () => {
  it.each([
    ["0.1.0", "0.1.1"],
    ["v3", "v4"],
    ["v0.9", "v0.10"],
    ["beta", "beta.1"],
    ["", "0.1.0"],
  ])("bumps %s to %s", (version, expected) => {
    expect(bumpSkillVersion(version)).toBe(expected);
  });
});

describe("buildSkillUpdatePayload", () => {
  const existingSkill = normalizeSkillDetail({
    id: "skill-prd",
    version: "v2.4",
    body: BODY,
    reviewed: false,
    provenance: "seed",
    status: "Draft",
    document: [],
  });
  const settings = {
    name: " PRD Analysis 2 ",
    category: "analysis" as const,
    description: " New text. ",
  };

  it("writes the settings into the front matter and keeps the version and status for a draft", () => {
    const payload = buildSkillUpdatePayload(existingSkill, settings, existingSkill.files, false);
    expect(payload).toMatchObject({
      version: "v2.4",
      reviewed: false,
      provenance: "seed",
      name: "PRD Analysis 2",
      description: "New text.",
      category: "Analysis",
      status: "Draft",
      hasCode: false,
    });
    expect(payload).not.toHaveProperty("documents");
    expect(payload.body).toContain("name: PRD Analysis 2\ndescription: New text.");
  });

  it("sends the edited SKILL.md and only UpdateSkillRequest's fields (the backend rejects others)", () => {
    const files = [{ ...existingSkill.files[0], content: `${BODY}\n\nEdited line.` }];
    const payload = buildSkillUpdatePayload(existingSkill, settings, files, false);
    expect(payload.body).toContain("Edited line.");
    expect(Object.keys(payload).sort()).toEqual(
      [
        "body",
        "category",
        "conflicts",
        "description",
        "hasCode",
        "name",
        "provenance",
        "reviewed",
        "status",
        "version",
      ].sort(),
    );
  });

  it("bumps the version, activates the skill and marks it reviewed when publishing", () => {
    const payload = buildSkillUpdatePayload(existingSkill, settings, existingSkill.files, true);
    expect(payload).toMatchObject({ version: "v2.5", reviewed: true, status: "Active" });
  });

  it("builds an agent-specific copy from the original with the copy's SKILL.md", () => {
    const files = [{ ...existingSkill.files[0], content: "# Edited for one agent" }];
    const payload = buildSkillCopyPayload(existingSkill, files);
    expect(payload).toMatchObject({ version: "v2.4", status: "Draft" });
    expect(payload.body).toContain("# Edited for one agent");
  });
});

describe("buildCreateSkillFormData", () => {
  it("sends a starter SKILL.md as a multipart draft, without an id", () => {
    const formData = buildCreateSkillFormData(
      { name: " Risk Scoring ", description: " Scores risk. ", creationMethod: "manual" },
      [],
    );
    expect(formData.get("Body")).toContain("name: Risk Scoring\ndescription: Scores risk.");
    expect(Object.fromEntries(formData.entries())).toMatchObject({
      Name: "Risk Scoring",
      Version: "0.1.0",
      Description: "Scores risk.",
      Status: "Draft",
      Reviewed: "false",
      HasCode: "false",
      Provenance: "manual",
    });
    expect(formData.has("Id")).toBe(false);
    expect(formData.getAll("documents")).toEqual([]);
  });

  it("uses an uploaded .md as the body and sends other files as documents", () => {
    const formData = buildCreateSkillFormData(
      { name: "Scorer", description: "Scores.", creationMethod: "upload" },
      [
        { name: "SKILL.md", content: "# Uploaded" },
        { name: "score.py", content: "print(1)" },
      ],
    );
    expect(formData.get("Body")).toContain("# Uploaded");
    expect(formData.get("HasCode")).toBe("true");
    expect(
      formData
        .getAll("documents")
        .map((document) => (document instanceof File ? document.name : "")),
    ).toEqual(["score.py"]);
  });
});
