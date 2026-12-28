import { apiRequest } from "../../../api/apiClient";
import { readBackendEnum } from "../../../api/backendEnums";
import { notSupported, readUserIdFromAddress, toUserAddress } from "../../../api/backendLimits";
import { fetchAllItems } from "../../../api/pagination";
import { fetchVersioned, updateVersioned } from "../../../api/versioned";
import { AppError } from "../../../errors";
import { asArray, asString, isObject } from "../../../utils/guards";
import { fetchAgents } from "../../agents";
import { fetchAllProjectRecords, invalidateProjectRecords } from "../../projects";
import { fetchWorkflows } from "../../workflows";
import { filledPhaseDrafts } from "../hooks/phaseDrafts";
import { fetchApprovedUsers } from "./peopleApi";
import {
  PROJECT_HEALTH_STATES,
  PROJECT_STATUSES,
  type CreateProjectFormValues,
  type FunctionalRole,
  type NamedOption,
  type ProjectDetail,
  type ProjectFormOptions,
  type ProjectMember,
  type ProjectStatus,
  type ProjectSummary,
  type ProjectUpdate,
  type ProjectWorkflow,
} from "../types";

/**
 * Projects on the backend: `name`, `description`, `status`, `startDate`, `tenantId`,
 * `domainId` and `projectManagerId` (each id comes back with its name), with members at
 * `/members`. The choices are `GET /domains` and `GET /tenants`. Knowledge, integrations and
 * activity have no endpoints and come back empty.
 */
const RESOURCE_PATH = "/projects";

/** `status` as the backend writes it. */
const STATUS_VALUES: Record<ProjectStatus, string> = {
  active: "active",
  inactive: "inactive",
  archived: "archived",
};

function projectPath(projectId: string, suffix = ""): string {
  return `${RESOURCE_PATH}/${encodeURIComponent(projectId)}${suffix}`;
}

function requireRecord(payload: unknown, resourceName = "project"): Record<string, unknown> {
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

export function normalizeNamedOption(payload: unknown): NamedOption {
  const record = requireRecord(payload, "option");
  return { id: asString(record.id), name: asString(record.name) };
}

// ---------- Domains and tenants ----------

/** `GET /domains` and `GET /tenants`: `[{ id, name }]`. */
async function fetchNamedOptions(path: "/domains" | "/tenants"): Promise<NamedOption[]> {
  return asArray(await apiRequest(path)).map(normalizeNamedOption);
}

/** For tests: nothing is cached any more. */
export function clearProjectReferenceCache(): void {}

// ---------- Normalization ----------

interface ProjectMembersData {
  members: ProjectMember[];
  roleCounts: Record<FunctionalRole, number>;
}

const NO_MEMBERS: ProjectMembersData = { members: [], roleCounts: {} };

/**
 * `ProjectResponse` → summary. Role counts need an extra request per project (see
 * `fetchProjectRowExtras`), so they start empty; workflow names are only read with the detail.
 */
export function normalizeProjectSummary(payload: unknown): ProjectSummary {
  const record = requireRecord(payload);
  return {
    id: asString(record.id),
    name: asString(record.name),
    configVersion: asString(record.configVersion),
    tenantName: asString(record.tenantName),
    domainName: asString(record.domainName),
    projectManagerName: asString(record.projectManagerName) || null,
    status: readBackendEnum(record.status, PROJECT_STATUSES),
    workflowIds: readStringList(record.workflows),
    workflowNames: [],
    roleCounts: {},
  };
}

/** A member (`{ userId, displayName, email, roles: [{ id, name }] }`), keyed by their address. */
export function normalizeMember(payload: unknown): ProjectMember | null {
  if (!isObject(payload) || !asString(payload.userId)) return null;
  const email = toUserAddress(payload.email, asString(payload.userId));
  const [firstRole] = asArray(payload.roles).filter(isObject);
  return {
    id: email.toLowerCase(),
    userId: asString(payload.userId),
    name: asString(payload.displayName) || email,
    email,
    role: asString(firstRole?.name),
  };
}

/** The project's members and how many hold each role. */
export function normalizeMembers(payload: unknown): ProjectMembersData {
  const members = asArray(payload)
    .map(normalizeMember)
    .filter((member): member is ProjectMember => member !== null);
  const roleCounts: Record<FunctionalRole, number> = {};
  members.forEach((member) => {
    if (member.role) roleCounts[member.role] = (roleCounts[member.role] ?? 0) + 1;
  });
  return { members, roleCounts };
}

export function normalizeProjectDetail(
  payload: unknown,
  related: {
    membersData?: ProjectMembersData;
    projectWorkflows?: readonly ProjectWorkflow[];
  } = {},
): ProjectDetail {
  const record = requireRecord(payload);
  const summary = normalizeProjectSummary(record);
  const { members, roleCounts } = related.membersData ?? NO_MEMBERS;
  const projectWorkflows = [...(related.projectWorkflows ?? [])];
  const workflowsById = new Map(projectWorkflows.map((workflow) => [workflow.id, workflow]));
  const assignedWorkflows = readStringList(record.workflows).map(
    (workflowId) =>
      workflowsById.get(workflowId) ?? { id: workflowId, name: workflowId, description: "" },
  );
  return {
    ...summary,
    workflowNames: assignedWorkflows.map((workflow) => workflow.name),
    roleCounts,
    description: asString(record.description),
    tenantId: asString(record.tenantId),
    domainId: asString(record.domainId),
    projectManagerId: asString(record.projectManagerId) || null,
    health: readBackendEnum(record.health, PROJECT_HEALTH_STATES),
    createdAt: asString(record.createdAt),
    startDate: asString(record.startDate),
    lastActivityAt: asString(record.lastActivityAt) || null,
    members,
    workflows: assignedWorkflows,
    projectWorkflows,
    availableAgentIds: readStringList(record.availableAgents),
    knowledgeItems: [],
    integrations: [],
    activity: [],
  };
}

// ---------- Reads ----------

/** Every page of `GET /projects`, shared with the top-bar switcher when both ask at once. */
function fetchAllProjectPayloads(): Promise<unknown[]> {
  return fetchAllProjectRecords();
}

export async function fetchProjectSummaries(): Promise<ProjectSummary[]> {
  const payloads = await fetchAllProjectPayloads();
  return payloads.map(normalizeProjectSummary);
}

async function fetchMembersData(projectId: string): Promise<ProjectMembersData> {
  return normalizeMembers(await fetchAllItems(projectPath(projectId, "/members")));
}

async function fetchProjectWorkflows(projectId: string): Promise<ProjectWorkflow[]> {
  const workflows = await fetchWorkflows(projectId);
  return workflows.map(({ id, name, description }) => ({ id, name, description }));
}

/**
 * Agents belong to their project on this backend too (`availableAgents` is not sent). The available
 * ones are those the backend will run: an agent that is not active is refused when a run starts.
 */
async function fetchAvailableAgentIds(projectId: string): Promise<string[]> {
  const agents = await fetchAgents(projectId);
  return agents.filter((agent) => agent.status === "active").map((agent) => agent.id);
}

/** The list column `GET /projects` doesn't include: member role counts. One request per row. */
export async function fetchProjectRowExtras(projectId: string) {
  const { roleCounts } = await fetchMembersData(projectId);
  return { roleCounts };
}

/**
 * `GET /projects/{id}` returns only id, name, description and status, so the rest comes from the
 * list. Workflows belong to their project on this backend: all of them are the assigned ones.
 */
async function fetchProjectRecord(projectId: string): Promise<Record<string, unknown>> {
  const [single, listed] = await Promise.all([
    apiRequest(projectPath(projectId)),
    fetchAllProjectPayloads(),
  ]);
  const fromList = listed.filter(isObject).find((project) => project.id === projectId);
  return { ...fromList, ...requireRecord(single) };
}

export async function fetchProjectDetail(projectId: string): Promise<ProjectDetail> {
  const [projectRecord, membersData, projectWorkflows, availableAgents] = await Promise.all([
    fetchProjectRecord(projectId),
    fetchMembersData(projectId),
    fetchProjectWorkflows(projectId),
    fetchAvailableAgentIds(projectId),
  ]);
  return normalizeProjectDetail(
    {
      ...projectRecord,
      workflows: projectWorkflows.map((workflow) => workflow.id),
      availableAgents,
    },
    { membersData, projectWorkflows },
  );
}

/** Domains and tenants; knowledge and integration catalogues have no endpoints yet. */
export async function fetchProjectFormOptions(): Promise<ProjectFormOptions> {
  const [domains, tenants] = await Promise.all([
    fetchNamedOptions("/domains"),
    fetchNamedOptions("/tenants"),
  ]);
  return { domains, tenants, knowledgeItems: [], integrations: [] };
}

// ---------- Writes ----------

/** `DELETE /projects/{id}`: the backend refuses while runs are in progress or once archived. */
export async function deleteProject(projectId: string): Promise<void> {
  const { version } = await fetchVersioned(projectPath(projectId));
  await apiRequest(projectPath(projectId), {
    method: "DELETE",
    headers: { "If-Match": version },
  });
  invalidateProjectRecords();
}

/**
 * A system administrator can move a project to any status (`PUT /admin/projects/{id}/status`); a
 * project administrator can only restrict it, through the project's own `PATCH`.
 */
async function setProjectStatus(projectId: string, status: ProjectStatus): Promise<void> {
  const { record, version } = await fetchVersioned(projectPath(projectId));
  const value = STATUS_VALUES[status];
  if (record.status === value) return;
  try {
    await apiRequest(`/admin/projects/${encodeURIComponent(projectId)}/status`, {
      method: "PUT",
      body: { status: value },
    });
  } catch (statusError) {
    if (!(statusError instanceof AppError) || statusError.code !== "FORBIDDEN") throw statusError;
    await updateVersioned(projectPath(projectId), { status: value }, { version });
  }
}

interface ProjectReferences {
  tenantId: string;
  domainId: string;
  projectManagerId: string | null;
}

/** The references as the backend takes them: an id, or null for "none". */
function buildReferencePayload({ tenantId, domainId, projectManagerId }: ProjectReferences) {
  return {
    tenantId: tenantId || null,
    domainId: domainId || null,
    projectManagerId: projectManagerId || null,
  };
}

/**
 * The backend generates the project id. `POST /projects` documents no response schema, so the
 * new project is read from the response when present, otherwise found by its (unique) name.
 */
async function resolveCreatedProject(payload: unknown, projectName: string): Promise<unknown> {
  if (isObject(payload) && asString(payload.id)) return payload;
  const createdProject = (await fetchAllProjectPayloads())
    .filter(isObject)
    .find((project) => asString(project.name).toLowerCase() === projectName.toLowerCase());
  if (!createdProject) {
    throw new AppError(
      "UNKNOWN_ERROR",
      "The project was created but couldn't be opened. Refresh the list.",
    );
  }
  return createdProject;
}

/**
 * `POST /projects`, then the initial status. A new project has no members (they're added on the
 * Configure page) and no workflows (they're created inside the project).
 */
export async function createProject(formValues: CreateProjectFormValues): Promise<ProjectDetail> {
  invalidateProjectRecords();
  const name = formValues.name.trim();
  const phases = filledPhaseDrafts(formValues.phases).map((phase) => ({
    name: phase.name.trim(),
    description: phase.description.trim(),
    roleIds: phase.roleIds,
  }));
  const createPayload = await apiRequest(RESOURCE_PATH, {
    method: "POST",
    body: {
      name,
      description: formValues.description.trim(),
      ...buildReferencePayload(formValues),
      // Created with the project, in one transaction: a refused phase leaves no half-made project.
      ...(phases.length > 0 ? { phases } : {}),
    },
  });
  const projectPayload = await resolveCreatedProject(createPayload, name);
  const project = normalizeProjectDetail(projectPayload);
  await setProjectStatus(project.id, formValues.status);
  invalidateProjectRecords();
  return { ...project, status: formValues.status };
}

interface ProjectDetailsChanges extends ProjectReferences {
  name: string;
  description: string;
}

/** The details the backend stores, as `PATCH /projects/{id}` takes them. */
function buildDetailsPayload(project: ProjectDetail, changes: Partial<ProjectDetailsChanges>) {
  const merged: ProjectDetailsChanges = {
    name: project.name,
    description: project.description,
    tenantId: project.tenantId,
    domainId: project.domainId,
    projectManagerId: project.projectManagerId,
    ...changes,
  };
  return {
    name: merged.name.trim(),
    description: merged.description.trim(),
    ...buildReferencePayload(merged),
    ...(project.startDate ? { startDate: project.startDate } : {}),
  };
}

/**
 * The user id behind a picker address: a user without an e-mail is addressed as `{id}@user.id`;
 * anyone else is found among the approved users by their e-mail.
 */
async function resolveUserId(address: string): Promise<string> {
  const idInAddress = readUserIdFromAddress(address);
  if (idInAddress) return idInAddress;
  const wanted = address.trim().toLowerCase();
  const user = (await fetchApprovedUsers()).find(
    (candidate) => candidate.email.toLowerCase() === wanted,
  );
  if (!user) throw new AppError("VALIDATION_ERROR", `No approved user has the address ${address}.`);
  return user.subject;
}

/** The id of the project role with this name (`GET /roles`). */
async function findProjectRoleId(roleName: string): Promise<string> {
  const role = (await fetchAllItems("/roles?scope=project"))
    .filter(isObject)
    .find((candidate) => asString(candidate.name).toLowerCase() === roleName.toLowerCase());
  if (!role) {
    throw new AppError("VALIDATION_ERROR", `"${roleName}" isn't a project role.`);
  }
  return asString(role.id);
}

/**
 * Saves one Configure section. Each endpoint returns what changed, so the rest of the detail
 * (members, workflows, reference names) is reused instead of re-fetched.
 */
export async function updateProject(
  project: ProjectDetail,
  update: ProjectUpdate,
): Promise<ProjectDetail> {
  const projectId = project.id;
  // Names and statuses in the shared project list may change.
  invalidateProjectRecords();
  const keep = {
    membersData: { members: project.members, roleCounts: project.roleCounts },
    projectWorkflows: project.projectWorkflows,
  };
  const withResponse = (projectPayload: unknown) => normalizeProjectDetail(projectPayload, keep);

  switch (update.section) {
    case "details":
    case "domain": {
      const changes: Partial<ProjectDetailsChanges> =
        update.section === "details"
          ? { name: update.name, description: update.description }
          : { domainId: update.domainId, projectManagerId: update.projectManagerId };
      const payload = await updateVersioned(
        projectPath(projectId),
        buildDetailsPayload(project, changes),
      );
      const stored = requireRecord(payload);
      return withResponse({
        ...stored,
        workflows: project.workflows.map(({ id }) => id),
        availableAgents: project.availableAgentIds,
      });
    }
    case "workflows":
      throw notSupported("Assigning workflows to a project");
    case "members": {
      const existingById = new Map(project.members.map((member) => [member.id, member]));
      const keptIds = new Set(update.members.map((member) => member.email));
      const addedMembers = update.members.filter((member) => !existingById.has(member.email));
      const reassignedMembers = update.members.filter((member) => {
        const existing = existingById.get(member.email);
        return existing !== undefined && existing.role !== member.role;
      });
      const removedMembers = project.members.filter((member) => !keptIds.has(member.id));
      // One request per member; sequential so a failure stops at the member that caused it.
      for (const member of addedMembers) {
        await apiRequest(projectPath(projectId, "/members"), {
          method: "POST",
          body: {
            userId: await resolveUserId(member.email),
            roleIds: member.role ? [await findProjectRoleId(member.role)] : [],
          },
        });
      }
      for (const member of reassignedMembers) {
        // PUT replaces the member's whole role set with the one role the editor shows.
        await apiRequest(
          projectPath(projectId, `/members/${existingById.get(member.email)?.userId}`),
          {
            method: "PUT",
            body: { roleIds: member.role ? [await findProjectRoleId(member.role)] : [] },
          },
        );
      }
      for (const member of removedMembers) {
        await apiRequest(projectPath(projectId, `/members/${member.userId}`), {
          method: "DELETE",
        });
      }
      const membersData = await fetchMembersData(projectId);
      return { ...project, members: membersData.members, roleCounts: membersData.roleCounts };
    }
    case "status": {
      await setProjectStatus(projectId, update.status);
      return { ...project, status: update.status };
    }
    default:
      throw new AppError("VALIDATION_ERROR", "Saving this section isn't available yet.");
  }
}
