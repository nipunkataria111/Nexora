/**
 * Seed data for the Skill Library mock API (global, not per project). Skills mirror the backend's
 * `SkillResponse`: the SKILL.md (`body`) carries the name in its front matter.
 */

export interface MockSkillInput {
  name: string;
  type: string;
  description: string;
  isRequired: boolean;
}

/** Mirrors the backend's `SkillResponse`. */
export interface MockSkill {
  id: string;
  /** null on skills created before the backend stored names. */
  name: string | null;
  version: string;
  hash: string;
  body: string;
  reviewed: boolean;
  requiredTools: string[];
  conflicts: string[];
  provenance: string | null;
  /** Names of the uploaded documents. */
  document: string[];
  description: string;
  category: string | null;
  status: string | null;
  updatedAt: string;
  hasCode: boolean;
  requiresApproval: boolean;
}

interface SkillSeed {
  id: string;
  name: string;
  version: string;
  status: string;
  category: string;
  updatedAt: string;
  description: string;
  instructions: string;
  inputs: MockSkillInput[];
  outputDescription: string;
  rolesAllowed: string[];
  script?: { name: string; content: string };
}

function buildExampleOutput(name: string, outputDescription: string): string {
  return [
    `## ${name}`,
    "",
    ...outputDescription
      .split(",")
      .map((section) => `- ${section.trim()}: sample content (simulated)`),
    "",
    "Generated from the sample project input.",
  ].join("\n");
}

/** SKILL.md mirrors the structured settings, as the backend would on save. */
export function buildSkillMarkdown(skill: {
  name: string;
  description: string;
  instructions: string;
  inputs: readonly MockSkillInput[];
  outputDescription: string;
  exampleOutput: string;
}): string {
  return [
    "---",
    `name: ${skill.name}`,
    `description: ${skill.description}`,
    "---",
    "",
    `# ${skill.name}`,
    "",
    "## Purpose",
    skill.description,
    "",
    "## Instructions",
    skill.instructions || "_Describe how the skill should behave._",
    "",
    "## Inputs",
    ...(skill.inputs.length > 0
      ? skill.inputs.map(
          (input) =>
            `- ${input.name} (${input.type}, ${input.isRequired ? "required" : "optional"}): ${input.description}`,
        )
      : ["- None"]),
    "",
    "## Outputs",
    `- Markdown: ${skill.outputDescription || "Describe the expected output."}`,
    "",
    "## Examples",
    "```",
    skill.exampleOutput,
    "```",
    "",
  ].join("\n");
}

export const SKILL_SEEDS: SkillSeed[] = [
  {
    id: "skill-prd-analysis",
    name: "PRD Analysis",
    version: "v2.4",
    status: "active",
    category: "analysis",
    updatedAt: "2026-10-08T10:00:00",
    description:
      "Extract requirements, personas, dependencies and risks from a product requirements document.",
    instructions:
      "Read the PRD end to end. List each requirement with a source citation. Flag ambiguous, conflicting or untestable statements. Summarize risks by severity.",
    inputs: [
      {
        name: "prd_document",
        type: "document",
        description: "PRD document (PDF, DOCX)",
        isRequired: true,
      },
      { name: "project_context", type: "text", description: "Project context", isRequired: true },
    ],
    outputDescription: "Requirement list, Gap and risk report",
    rolesAllowed: ["Product Owner", "Business Analyst"],
  },
  {
    id: "skill-fsd-analysis",
    name: "FSD Analysis",
    version: "v1.2",
    status: "active",
    category: "analysis",
    updatedAt: "2026-10-02T10:00:00",
    description: "Break a functional specification into capabilities and trace them to the PRD.",
    instructions:
      "Map each functional area to interfaces and data. Flag missing error handling and non-functional requirements.",
    inputs: [
      {
        name: "fsd_document",
        type: "document",
        description: "FSD document (PDF, DOCX)",
        isRequired: true,
      },
    ],
    outputDescription: "Capability map, Traceability matrix",
    rolesAllowed: ["Business Analyst", "Developer"],
  },
  {
    id: "skill-requirement-analysis",
    name: "Requirement Analysis",
    version: "v1.8",
    status: "active",
    category: "analysis",
    updatedAt: "2026-09-28T10:00:00",
    description: "Score requirements for clarity, completeness and testability.",
    instructions:
      "Normalize each requirement, remove duplicates, and tag priority and testability. Note open questions.",
    inputs: [
      { name: "requirements", type: "text", description: "Raw requirement list", isRequired: true },
    ],
    outputDescription: "Normalized requirement set, Open questions",
    rolesAllowed: ["Business Analyst", "QA Engineer"],
  },
  {
    id: "skill-user-story-generation",
    name: "User Story Generation",
    version: "v3.1",
    status: "active",
    category: "generation",
    updatedAt: "2026-10-04T10:00:00",
    description: "Turn analyzed requirements into well-formed user stories.",
    instructions:
      "Write one story per requirement using As a / I want / So that, followed by Given/When/Then acceptance criteria.",
    inputs: [
      {
        name: "requirements",
        type: "text",
        description: "Analyzed requirements",
        isRequired: true,
      },
    ],
    outputDescription: "User stories, Acceptance criteria",
    rolesAllowed: ["Product Owner", "Business Analyst"],
  },
  {
    id: "skill-acceptance-criteria",
    name: "Acceptance Criteria Generation",
    version: "v1.1",
    status: "active",
    category: "generation",
    updatedAt: "2026-09-30T10:00:00",
    description: "Draft Given/When/Then acceptance criteria for each story.",
    instructions:
      "For every user story, write Given/When/Then criteria covering the happy path and edge cases.",
    inputs: [{ name: "stories", type: "text", description: "User stories", isRequired: true }],
    outputDescription: "Acceptance criteria",
    rolesAllowed: ["Product Owner", "QA Engineer"],
  },
  {
    id: "skill-test-case-generation",
    name: "Test Case Generation",
    version: "v1.0",
    status: "active",
    category: "testing",
    updatedAt: "2026-10-06T10:00:00",
    description:
      "Generate functional, negative and boundary test cases from requirements or stories.",
    instructions: "Produce positive, negative and edge-case tests for each acceptance criterion.",
    inputs: [{ name: "stories", type: "text", description: "User stories", isRequired: true }],
    outputDescription: "Test cases, Coverage summary",
    rolesAllowed: ["QA Engineer"],
    script: {
      name: "generate_cases.py",
      content:
        '"""Expands acceptance criteria into boundary-value test cases."""\n\n\ndef expand(criteria):\n    return [f"{criterion} (boundary)" for criterion in criteria]\n',
    },
  },
  {
    id: "skill-defect-analysis",
    name: "Defect Analysis",
    version: "v0.3",
    status: "draft",
    category: "analysis",
    updatedAt: "2026-10-01T10:00:00",
    description: "Cluster defects by root cause and recommend priority.",
    instructions:
      "Group defects by component and likely root cause. Suggest severity and owner for each cluster.",
    inputs: [{ name: "defects", type: "text", description: "Defect export", isRequired: true }],
    outputDescription: "Defect clusters, Priority suggestions",
    rolesAllowed: ["QA Engineer", "Developer"],
  },
  {
    id: "skill-documentation-generation",
    name: "Documentation Generation",
    version: "v0.8",
    status: "inactive",
    category: "documentation",
    updatedAt: "2026-09-19T10:00:00",
    description: "Produce technical and release documentation from project artifacts.",
    instructions:
      "Summarize changes, interfaces and known issues into release notes and a technical overview.",
    inputs: [
      { name: "artifacts", type: "text", description: "Project artifacts", isRequired: true },
    ],
    outputDescription: "Release notes, Technical overview",
    rolesAllowed: ["Developer"],
  },
];

function toPascalCase(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

/** A stable stand-in for the backend's content hash. */
export function hashSkillBody(body: string): string {
  let hash = 0;
  for (const character of body) hash = (hash * 31 + character.charCodeAt(0)) | 0;
  return `sha-${(hash >>> 0).toString(16)}`;
}

export function createSeedSkills(): MockSkill[] {
  return SKILL_SEEDS.map((seed) => {
    const body = buildSkillMarkdown({
      ...seed,
      exampleOutput: buildExampleOutput(seed.name, seed.outputDescription),
    });
    return {
      id: seed.id,
      name: seed.name,
      version: seed.version,
      hash: hashSkillBody(body),
      body,
      reviewed: seed.status === "active",
      requiredTools: [],
      conflicts: [],
      provenance: "seed",
      document: seed.script ? [seed.script.name] : [],
      description: seed.description,
      category: toPascalCase(seed.category),
      status: toPascalCase(seed.status),
      updatedAt: `${seed.updatedAt}Z`,
      hasCode: Boolean(seed.script),
      requiresApproval: false,
    };
  });
}
