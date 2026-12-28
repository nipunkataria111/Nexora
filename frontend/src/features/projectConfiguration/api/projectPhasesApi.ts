import { apiRequest } from "../../../api/apiClient";
import { asArray, asString, isObject } from "../../../utils/guards";
import { AppError } from "../../../errors";
import {
  type NewPhase,
  type PhaseChanges,
  type PhasePlan,
  type PhaseRole,
  type PhaseWorkflow,
  type PlanPhase,
} from "../types";

/**
 * `/projects/{id}/phases`. Every change answers with the whole plan, because one change can move or
 * rewire other phases. The backend also says what may be done next (`canDelete`, `editable`), so
 * the screens repeat none of its rules. A phase only organises work: it has no state.
 */
function phasesPath(projectId: string, suffix = ""): string {
  return `/projects/${encodeURIComponent(projectId)}/phases${suffix}`;
}

function ifMatch(phase: PlanPhase) {
  return { "If-Match": `"${phase.rowVersion}"` };
}

function readIds(value: unknown): string[] {
  return asArray(value)
    .map((item) => asString(item))
    .filter(Boolean);
}

export function normalizeRole(payload: unknown): PhaseRole | null {
  if (!isObject(payload) || !asString(payload.id)) return null;
  return {
    id: asString(payload.id),
    name: asString(payload.name),
    description: asString(payload.description),
  };
}

function normalizeWorkflow(payload: unknown): PhaseWorkflow | null {
  if (!isObject(payload) || !asString(payload.workflowId)) return null;
  return { workflowId: asString(payload.workflowId), name: asString(payload.name) };
}

function normalizePhase(payload: unknown): PlanPhase {
  if (!isObject(payload) || !asString(payload.id)) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid phase from the server.");
  }
  return {
    id: asString(payload.id),
    name: asString(payload.name),
    description: asString(payload.description),
    position: Number(payload.position),
    followsPrevious: payload.followsPrevious === true,
    roles: asArray(payload.roles)
      .map(normalizeRole)
      .filter((role): role is PhaseRole => role !== null),
    roleRestricted: payload.roleRestricted === true,
    canAccess: payload.canAccess !== false,
    dependsOn: readIds(payload.dependsOn),
    canDelete: payload.canDelete === true,
    rowVersion: Number(payload.rowVersion),
    workflows: asArray(payload.workflows)
      .map(normalizeWorkflow)
      .filter((workflow): workflow is PhaseWorkflow => workflow !== null),
    hiddenWorkflowCount: Number(payload.hiddenWorkflowCount) || 0,
  };
}

export function normalizePhasePlan(payload: unknown): PhasePlan {
  if (!isObject(payload)) {
    throw new AppError("UNKNOWN_ERROR", "Received invalid phases from the server.");
  }
  return {
    editable: payload.editable === true,
    phases: asArray(payload.phases).map(normalizePhase),
  };
}

/**
 * The project roles a phase can be given, as the backend lists them (new roles appear by themselves).
 * Without a project (one is being created) the backend answers for the person creating it.
 */
export async function fetchPhaseRoleOptions(projectId: string | null): Promise<PhaseRole[]> {
  const path = projectId
    ? `/projects/${encodeURIComponent(projectId)}/workflows/role-options`
    : "/project-creation/role-options";
  const payload = await apiRequest(path);
  return asArray(isObject(payload) ? payload.items : [])
    .map(normalizeRole)
    .filter((role): role is PhaseRole => role !== null);
}

export async function fetchPhasePlan(projectId: string): Promise<PhasePlan> {
  return normalizePhasePlan(await apiRequest(phasesPath(projectId)));
}

export async function createPhase(projectId: string, phase: NewPhase): Promise<PhasePlan> {
  return normalizePhasePlan(
    await apiRequest(phasesPath(projectId), { method: "POST", body: phase }),
  );
}

export async function updatePhase(
  projectId: string,
  phase: PlanPhase,
  changes: PhaseChanges,
): Promise<PhasePlan> {
  return normalizePhasePlan(
    await apiRequest(phasesPath(projectId, `/${phase.id}`), {
      method: "PATCH",
      body: changes,
      headers: ifMatch(phase),
    }),
  );
}

export async function deletePhase(projectId: string, phase: PlanPhase): Promise<PhasePlan> {
  return normalizePhasePlan(
    await apiRequest(phasesPath(projectId, `/${phase.id}`), {
      method: "DELETE",
      headers: ifMatch(phase),
    }),
  );
}

export async function reorderPhases(projectId: string, phaseIds: string[]): Promise<PhasePlan> {
  return normalizePhasePlan(
    await apiRequest(phasesPath(projectId, "/order"), { method: "PUT", body: { phaseIds } }),
  );
}

/** Replaces the phase's workflows, in the given order. */
export async function setPhaseWorkflows(
  projectId: string,
  phase: PlanPhase,
  workflowIds: string[],
): Promise<PhasePlan> {
  return normalizePhasePlan(
    await apiRequest(phasesPath(projectId, `/${phase.id}/workflows`), {
      method: "PUT",
      body: { workflowIds },
      headers: ifMatch(phase),
    }),
  );
}
