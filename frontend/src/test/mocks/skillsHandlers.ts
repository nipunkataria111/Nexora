import { delay, http, HttpResponse } from "msw";
import {
  ensureMockAgentSkillCopy,
  listAgentsUsingSkill,
  lookupMockAgent,
  resolveMockAgentSkillBase,
} from "./agentsHandlers";
import {
  API_PREFIX,
  conflictProblem,
  notFoundProblem,
  nowIso,
  readJsonBody,
  readString,
  readStringList,
  validationProblem,
} from "./mockHttp";
import { createSeedSkills, hashSkillBody, type MockSkill } from "./skillsMockData";

let skills = createSeedSkills();
/** Agent-specific copies, keyed by `${projectId}/${agentId}/${skillId}`. */
let agentSkillCopies = new Map<string, MockSkill>();

export function resetSkillsMockDatabase(): void {
  skills = createSeedSkills();
  agentSkillCopies = new Map();
}

function findSkill(skillId: unknown): MockSkill | null {
  return skills.find((candidate) => candidate.id === skillId) ?? null;
}

function replaceSkill(existingSkill: MockSkill, updatedSkill: MockSkill): void {
  skills = skills.map((candidate) => (candidate === existingSkill ? updatedSkill : candidate));
}

/** The backend assigns ids; the mock derives one from the skill's name. */
function generateSkillId(name: string): string {
  const slug = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");
  let candidateId = `skill-${slug || "new"}`;
  for (let suffix = 2; findSkill(candidateId); suffix += 1) candidateId = `skill-${slug}-${suffix}`;
  return candidateId;
}

/** `UpdateSkillRequest`'s fields; like the backend, the mock rejects a request with any other. */
const UPDATE_SKILL_FIELDS = new Set([
  "body",
  "reviewed",
  "name",
  "conflicts",
  "provenance",
  "version",
  "description",
  "category",
  "status",
  "hasCode",
]);

function rejectUnknownFields(body: Record<string, unknown>) {
  const unknownFields = Object.keys(body).filter((field) => !UPDATE_SKILL_FIELDS.has(field));
  return unknownFields.length > 0
    ? validationProblem(
        Object.fromEntries(unknownFields.map((field) => [field, `${field} isn't a known field.`])),
      )
    : null;
}

/** `UpdateSkillRequest` → stored fields (anything not sent keeps its current value). */
function readSkillUpdate(body: Record<string, unknown>, existingSkill: MockSkill): MockSkill {
  const nextBody = typeof body.body === "string" ? body.body : existingSkill.body;
  return {
    ...existingSkill,
    version: readString(body, "version") || existingSkill.version,
    name: readString(body, "name") || existingSkill.name,
    body: nextBody,
    hash: hashSkillBody(nextBody),
    reviewed: typeof body.reviewed === "boolean" ? body.reviewed : existingSkill.reviewed,
    conflicts: readStringList(body, "conflicts"),
    provenance: readString(body, "provenance") || existingSkill.provenance,
    description: readString(body, "description") || existingSkill.description,
    category:
      body.category === null ? null : readString(body, "category") || existingSkill.category,
    status: readString(body, "status") || existingSkill.status,
    hasCode: typeof body.hasCode === "boolean" ? body.hasCode : existingSkill.hasCode,
    updatedAt: nowIso(),
  };
}

function readFormText(formData: FormData, fieldName: string): string {
  const value = formData.get(fieldName);
  return typeof value === "string" ? value : "";
}

/** File parts (MSW's parser has its own File class, so this checks for "not a string"). */
function readFormFileNames(formData: FormData, fieldName: string): string[] {
  return formData
    .getAll(fieldName)
    .filter((value): value is File => typeof value !== "string")
    .map((file) => file.name);
}

const COLLECTION = `${API_PREFIX}/skills`;
const RESOURCE = `${COLLECTION}/:skillId`;
const AGENT_SKILLS = `${API_PREFIX}/projects/:projectId/agents/:agentId/skills`;

export const skillsHandlers = [
  http.get(COLLECTION, async () => {
    await delay(150);
    return HttpResponse.json(skills);
  }),

  http.get(RESOURCE, async ({ params }) => {
    await delay(120);
    const skill = findSkill(params.skillId);
    return skill ? HttpResponse.json(skill) : notFoundProblem();
  }),

  // Multipart, and (as documented) no response body: the client finds the new skill in the list.
  http.post(COLLECTION, async ({ request }) => {
    const formData = await request.formData();
    const body = readFormText(formData, "Body");
    const version = readFormText(formData, "Version");
    const fieldErrors: Record<string, string> = {};
    if (!body.trim()) fieldErrors.body = "Body is required.";
    if (!version) fieldErrors.version = "Version is required.";
    if (Object.keys(fieldErrors).length > 0) return validationProblem(fieldErrors);
    await delay(300);
    const name = readFormText(formData, "Name").trim() || null;
    const createdSkill: MockSkill = {
      id: generateSkillId(name ?? "skill"),
      name,
      version,
      hash: hashSkillBody(body),
      body,
      reviewed: readFormText(formData, "Reviewed") === "true",
      requiredTools: formData.getAll("RequiredTools").map(String),
      conflicts: formData.getAll("Conflicts").map(String),
      provenance: readFormText(formData, "Provenance") || null,
      document: readFormFileNames(formData, "documents"),
      description: readFormText(formData, "Description"),
      category: readFormText(formData, "Category") || null,
      status: readFormText(formData, "Status") || "Draft",
      updatedAt: nowIso(),
      hasCode: readFormText(formData, "HasCode") === "true",
      requiresApproval: readFormText(formData, "RequiresApproval") === "true",
    };
    skills = [...skills, createdSkill];
    return new HttpResponse(null, { status: 200 });
  }),

  http.put(RESOURCE, async ({ params, request }) => {
    const existingSkill = findSkill(params.skillId);
    if (!existingSkill) return notFoundProblem();
    const requestBody = await readJsonBody(request);
    const unknownFieldsProblem = rejectUnknownFields(requestBody);
    if (unknownFieldsProblem) return unknownFieldsProblem;
    const updatedSkill = readSkillUpdate(requestBody, existingSkill);
    if (!updatedSkill.body.trim()) return validationProblem({ body: "Body is required." });
    await delay(300);
    replaceSkill(existingSkill, updatedSkill);
    return HttpResponse.json(updatedSkill);
  }),

  http.put(`${RESOURCE}/status`, async ({ params, request }) => {
    const existingSkill = findSkill(params.skillId);
    if (!existingSkill) return notFoundProblem();
    const status = readString(await readJsonBody(request), "status");
    if (!status) return validationProblem({ status: "Status is required." });
    await delay(200);
    const updatedSkill: MockSkill = { ...existingSkill, status, updatedAt: nowIso() };
    replaceSkill(existingSkill, updatedSkill);
    return HttpResponse.json(updatedSkill);
  }),

  // No response body is documented; the copy starts as a draft.
  http.post(`${RESOURCE}/duplicate`, async ({ params }) => {
    const original = findSkill(params.skillId);
    if (!original) return notFoundProblem();
    await delay(250);
    const copyBody = original.body.replace(/^name:\s*(.+)$/m, "name: $1 (copy)");
    const copyName = original.name ? `${original.name} (copy)` : null;
    skills = [
      ...skills,
      {
        ...original,
        id: generateSkillId(copyName ?? "skill"),
        name: copyName,
        body: copyBody,
        hash: hashSkillBody(copyBody),
        status: "Draft",
        reviewed: false,
        updatedAt: nowIso(),
      },
    ];
    return new HttpResponse(null, { status: 200 });
  }),

  // The response isn't documented; the mock answers with a simulated output.
  http.post(`${RESOURCE}/test`, async ({ params }) => {
    const skill = findSkill(params.skillId);
    if (!skill) return notFoundProblem();
    await delay(400);
    return HttpResponse.json({ output: `## Test run\n\n${skill.id} ran on sample input.` });
  }),

  // Assumed behaviour (not documented): a skill agents still use can't be deleted.
  http.delete(RESOURCE, async ({ params }) => {
    const skill = findSkill(params.skillId);
    if (!skill) return notFoundProblem();
    const consumers = listAgentsUsingSkill(skill.id);
    if (consumers.length > 0) {
      return conflictProblem(
        `${skill.id} is used by ${consumers.length} agent${consumers.length === 1 ? "" : "s"}. Remove it from them first.`,
      );
    }
    await delay(200);
    skills = skills.filter((candidate) => candidate !== skill);
    return new HttpResponse(null, { status: 200 });
  }),

  // An agent's skills: its own copy where it has one, otherwise the library original.
  http.get(AGENT_SKILLS, async ({ params }) => {
    const projectId = String(params.projectId);
    const agent = lookupMockAgent(projectId, String(params.agentId));
    if (!agent) return notFoundProblem();
    await delay(120);
    return HttpResponse.json(
      agent.skills
        .map(
          (skillId) =>
            agentSkillCopies.get(`${projectId}/${agent.id}/${skillId}`) ?? findSkill(skillId),
        )
        .filter(Boolean),
    );
  }),

  // One of the agent's skills, by the id the agent lists it under: its own copy, or the original.
  http.get(`${AGENT_SKILLS}/:skillId`, async ({ params }) => {
    const projectId = String(params.projectId);
    const agent = lookupMockAgent(projectId, String(params.agentId));
    const skillId = String(params.skillId);
    if (!agent || !agent.skills.includes(skillId)) return notFoundProblem();
    const skill = agentSkillCopies.get(`${projectId}/${agent.id}/${skillId}`) ?? findSkill(skillId);
    await delay(120);
    return skill ? HttpResponse.json(skill) : notFoundProblem();
  }),

  // Addressed by the id the agent lists the skill under: its copy's id once it has one. (The
  // backend 404s the library id then; a skill the agent uses as is is still found by its id.)
  http.put(`${AGENT_SKILLS}/:skillId`, async ({ params, request }) => {
    const projectId = String(params.projectId);
    const agent = lookupMockAgent(projectId, String(params.agentId));
    const skillId = String(params.skillId);
    if (!agent || !agent.skills.includes(skillId)) return notFoundProblem();
    const original = findSkill(resolveMockAgentSkillBase(skillId));
    if (!original) return notFoundProblem();
    const requestBody = await readJsonBody(request);
    const unknownFieldsProblem = rejectUnknownFields(requestBody);
    if (unknownFieldsProblem) return unknownFieldsProblem;
    const copyId = ensureMockAgentSkillCopy(agent, skillId);
    const copyKey = `${projectId}/${agent.id}/${copyId}`;
    const updatedCopy = {
      ...readSkillUpdate(requestBody, agentSkillCopies.get(copyKey) ?? original),
      id: copyId,
    };
    await delay(200);
    agentSkillCopies.set(copyKey, updatedCopy);
    return HttpResponse.json(updatedCopy);
  }),
];
