import { delay, http, HttpResponse } from "msw";
import { buildSlugId } from "../../utils/buildSlugId";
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
import {
  buildMockMember,
  createSeedProjects,
  MOCK_DOMAINS,
  MOCK_TENANTS,
  type MockProject,
} from "./projectsMockData";

let projects = createSeedProjects();
let domains = [...MOCK_DOMAINS];
let tenants = [...MOCK_TENANTS];

export function resetProjectsMockDatabase(): void {
  projects = createSeedProjects();
  domains = [...MOCK_DOMAINS];
  tenants = [...MOCK_TENANTS];
}

/** Lets project-scoped mocks (agents, skills, workflows) check the project exists. */
export function lookupMockProject(projectId: string): MockProject | null {
  return projects.find((candidate) => candidate.id === projectId) ?? null;
}

const PROJECT_STATUSES = ["Active", "Inactive", "Archived"] as const;

/** `ProjectResponse`: members are served separately by `/members`. */
function toProjectResponse(project: MockProject) {
  const response: Partial<MockProject> = { ...project };
  delete response.members;
  return response;
}

function toMembersResponse(project: MockProject) {
  const functionalRoleCounts: Record<string, number> = {};
  project.members.forEach((member) => {
    functionalRoleCounts[member.functionalRole] =
      (functionalRoleCounts[member.functionalRole] ?? 0) + 1;
  });
  return { members: project.members, functionalRoleCounts };
}

function isNameTaken(name: string, exceptProjectId: string | null) {
  return projects.some(
    (candidate) =>
      candidate.id !== exceptProjectId && candidate.name.toLowerCase() === name.toLowerCase(),
  );
}

/** `UpdateProjectDetailsRequest` / the detail fields of create and update. */
function readDetailFields(body: Record<string, unknown>) {
  return {
    description: readString(body, "description"),
    phase: readString(body, "phase") || null,
    tenantId: readString(body, "tenantId") || null,
    domainId: readString(body, "domainId") || null,
    projectManager: readString(body, "projectManager") || null,
    startDate: readString(body, "startDate") || null,
  };
}

function replaceProject(updatedProject: MockProject) {
  projects = projects.map((candidate) =>
    candidate.id === updatedProject.id ? updatedProject : candidate,
  );
  return updatedProject;
}

function touch(project: MockProject): Pick<MockProject, "configVersion" | "lastActivityAt"> {
  return { configVersion: String(Number(project.configVersion) + 1), lastActivityAt: nowIso() };
}

function optionHandlers(
  path: string,
  readOptions: () => typeof domains,
  add: (name: string) => void,
) {
  return [
    http.get(`${API_PREFIX}/${path}`, () => HttpResponse.json(readOptions())),
    http.post(`${API_PREFIX}/${path}`, async ({ request }) => {
      const name = readString(await readJsonBody(request), "name");
      if (!name) return validationProblem({ name: "Name is required." });
      add(name);
      return HttpResponse.json(readOptions().at(-1));
    }),
  ];
}

/**
 * Stores a project from a `CreateProjectRequest`, generating its id as the backend does.
 * Exported so tests can vary only the response of `POST /projects`.
 */
export function createMockProject(body: Record<string, unknown>): MockProject {
  const name = readString(body, "name");
  const createdProject: MockProject = {
    id: buildSlugId(name, "project"),
    name,
    configVersion: "1",
    status: "Inactive",
    health: null,
    createdAt: nowIso(),
    lastActivityAt: nowIso(),
    ...readDetailFields(body),
    workflows: readStringList(body, "workflows"),
    availableAgents: [],
    members: [],
  };
  projects = [...projects, createdProject];
  return createdProject;
}

const RESOURCE = `${API_PREFIX}/projects`;

export const projectsHandlers = [
  ...optionHandlers(
    "domains",
    () => domains,
    (name) => {
      domains = [...domains, { id: crypto.randomUUID(), name }];
    },
  ),
  ...optionHandlers(
    "tenants",
    () => tenants,
    (name) => {
      tenants = [...tenants, { id: crypto.randomUUID(), name }];
    },
  ),

  // `ProjectResponsePage`.
  http.get(RESOURCE, async ({ request }) => {
    await delay(150);
    const searchParams = new URL(request.url).searchParams;
    const offset = Number(searchParams.get("offset") ?? 0);
    const limit = Number(searchParams.get("limit") ?? 20);
    return HttpResponse.json({
      items: projects.slice(offset, offset + limit).map(toProjectResponse),
      offset,
      limit,
      total: projects.length,
    });
  }),

  http.get(`${RESOURCE}/:projectId`, async ({ params }) => {
    await delay(120);
    const project = lookupMockProject(String(params.projectId));
    return project ? HttpResponse.json(toProjectResponse(project)) : notFoundProblem();
  }),

  // A project has no phases until a test adds some (tests override this).
  http.get(`${RESOURCE}/:projectId/phases`, () =>
    HttpResponse.json({ editable: false, phases: [] }),
  ),

  http.post(RESOURCE, async ({ request }) => {
    const body = await readJsonBody(request);
    const name = readString(body, "name");
    if (!name) return validationProblem({ name: "Name is required." });
    if (isNameTaken(name, null)) {
      return validationProblem({ name: "A project with this name already exists." });
    }
    await delay(300);
    return HttpResponse.json(toProjectResponse(createMockProject(body)));
  }),

  http.put(`${RESOURCE}/:projectId/details`, async ({ params, request }) => {
    const project = lookupMockProject(String(params.projectId));
    if (!project) return notFoundProblem();
    const body = await readJsonBody(request);
    const name = readString(body, "name");
    if (!name) return validationProblem({ name: "Name is required." });
    if (isNameTaken(name, project.id)) {
      return validationProblem({ name: "A project with this name already exists." });
    }
    await delay(250);
    const updatedProject = replaceProject({
      ...project,
      ...touch(project),
      name,
      ...readDetailFields(body),
    });
    return HttpResponse.json(toProjectResponse(updatedProject));
  }),

  http.put(`${RESOURCE}/:projectId/workflows`, async ({ params, request }) => {
    const project = lookupMockProject(String(params.projectId));
    if (!project) return notFoundProblem();
    const workflows = readStringList(await readJsonBody(request), "workflows");
    await delay(250);
    const updatedProject = replaceProject({ ...project, ...touch(project), workflows });
    return HttpResponse.json(toProjectResponse(updatedProject));
  }),

  http.put(`${RESOURCE}/:projectId/status`, async ({ params, request }) => {
    const project = lookupMockProject(String(params.projectId));
    if (!project) return notFoundProblem();
    const status = readString(await readJsonBody(request), "status");
    const knownStatus = PROJECT_STATUSES.find((candidate) => candidate === status);
    if (!knownStatus) {
      return validationProblem({ status: "Status must be Active, Inactive or Archived." });
    }
    await delay(200);
    const updatedProject = replaceProject({
      ...project,
      status: knownStatus,
      lastActivityAt: nowIso(),
    });
    return HttpResponse.json({
      projectId: updatedProject.id,
      status: updatedProject.status,
      lastActivityAt: updatedProject.lastActivityAt,
    });
  }),

  http.get(`${RESOURCE}/:projectId/members`, async ({ params }) => {
    const project = lookupMockProject(String(params.projectId));
    if (!project) return notFoundProblem();
    await delay(120);
    return HttpResponse.json(toMembersResponse(project));
  }),

  http.post(`${RESOURCE}/:projectId/members`, async ({ params, request }) => {
    const project = lookupMockProject(String(params.projectId));
    if (!project) return notFoundProblem();
    const body = await readJsonBody(request);
    const email = readString(body, "email").toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      return validationProblem({ email: "Enter a valid email address." });
    }
    if (project.members.some((member) => member.email === email)) {
      return conflictProblem(`${email} is already a member of this project.`);
    }
    await delay(150);
    const displayName = email
      .split("@")[0]
      .split(/[._-]/)
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      .join(" ");
    const member = buildMockMember(email, displayName, readString(body, "functionalRole"));
    replaceProject({ ...project, members: [...project.members, member] });
    return HttpResponse.json(member);
  }),
];
