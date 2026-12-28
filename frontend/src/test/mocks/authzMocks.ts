import { http, HttpResponse } from "msw";
import { SNAPSHOT, type SnapshotRole } from "../authzSnapshot";
import { API_PREFIX } from "./mockHttp";

/**
 * The signed-in mock user, as the backend would describe them. Every decision comes from the backend's exported snapshot or is stated as a
 * plain capability map: there are no role names or permission codes in this file.
 */
export interface MockPersona {
  displayName: string;
  /** The signed-in account's id (matches a user in the mock admin database when a test needs "my own row"). */
  userId?: string;
  isPlatformAdmin: boolean;
  systemRoleNames: string[];
  projectRoleNames: string[];
  /** The backend's answer for platform actions. */
  platform: Record<string, boolean>;
  /** The backend's answer for project actions, in the project asked about. */
  project: Record<string, boolean>;
}

const MOCK_PROJECT_ID = "healthcare-claims";

/** The role the backend marks as the platform exception (found by the catalogue's `kind`, never by name). */
function platformAdministratorRole(): SnapshotRole {
  const exceptionCodes = new Set(
    SNAPSHOT.permissions.filter((who) => who.kind === "platform_exception").map((who) => who.code),
  );
  const role = SNAPSHOT.roles.find((role) =>
    role.permissions.some((code) => exceptionCodes.has(code)),
  );
  if (!role) throw new Error("the snapshot has no role carrying the platform exception");
  return role;
}

/** Someone who administers the platform: the backend's decisions for that role, and for a project they are not a member of. */
export function administratorPersona(): MockPersona {
  const role = platformAdministratorRole();
  return {
    displayName: "Michael Lee",
    isPlatformAdmin: true,
    systemRoleNames: [role.name],
    projectRoleNames: [],
    platform: role.capabilities.platform,
    project: role.implicitProject,
  };
}

/** A persona built from real roles in the snapshot (their decisions, merged: a held role only ever adds). */
export function personaOfRoles(roleNames: string[], displayName = "Test User"): MockPersona {
  const roles = roleNames.map((name) => {
    const role = SNAPSHOT.roles.find((role) => role.name === name);
    if (!role) throw new Error(`no role '${name}' in the snapshot`);
    return role;
  });
  const merge = (pick: (role: SnapshotRole) => Record<string, boolean>) => {
    const out: Record<string, boolean> = {};
    for (const role of roles)
      for (const [id, allowed] of Object.entries(pick(role))) out[id] = out[id] || allowed;
    return out;
  };
  return {
    displayName,
    isPlatformAdmin: roles.some((role) => Object.keys(role.implicitProject).length > 0),
    systemRoleNames: roles.filter((role) => role.scope === "system").map((role) => role.name),
    projectRoleNames: roles.filter((role) => role.scope === "project").map((role) => role.name),
    platform: merge((role) => (role.scope === "system" ? role.capabilities.platform : {})),
    project: merge((role) => (role.scope === "project" ? role.capabilities.project : {})),
  };
}

/** A persona allowed exactly these actions (platform or project, whichever each one is): for targeted cases. */
export function personaAllowing(actionIds: string[], displayName = "Test User"): MockPersona {
  const platform: Record<string, boolean> = {};
  const project: Record<string, boolean> = {};
  for (const action of SNAPSHOT.actions) {
    const target = action.scope === "platform" ? platform : project;
    target[action.id] = actionIds.includes(action.id);
  }
  return {
    displayName,
    isPlatformAdmin: false,
    systemRoleNames: [],
    projectRoleNames: [],
    platform,
    project,
  };
}

/** Approved, but the backend allows nothing. */
export function personaWithNoAccess(): MockPersona {
  return personaAllowing([], "Member");
}

let persona: MockPersona | null = null;

export function setMockPersona(next: MockPersona): void {
  persona = next;
}
export function resetMockPersona(): void {
  persona = null;
}
export function currentMockPersona(): MockPersona {
  return persona ?? administratorPersona();
}

export function meResponse(who: MockPersona) {
  return {
    userId: who.userId ?? "mock-user",
    status: "approved",
    displayName: who.displayName,
    systemRoles: who.systemRoleNames,
    isPlatformAdmin: who.isPlatformAdmin,
    memberships: [{ projectId: MOCK_PROJECT_ID, roles: who.projectRoleNames, permissions: [] }],
  };
}

export const authzHandlers = [
  http.get(`${API_PREFIX}/me`, () => HttpResponse.json(meResponse(currentMockPersona()))),
  http.get(`${API_PREFIX}/me/capabilities`, ({ request }) => {
    const who = currentMockPersona();
    const projectId = new URL(request.url).searchParams.get("projectId");
    return HttpResponse.json({
      policyEpoch: 1,
      platform: who.platform,
      project: projectId ? { id: projectId, actions: who.project } : null,
      implicitProject: who.isPlatformAdmin ? who.project : null,
    });
  }),
  http.post(`${API_PREFIX}/authz/simulate`, () => {
    const who = currentMockPersona();
    return HttpResponse.json({ policyEpoch: 1, platform: who.platform, project: who.project });
  }),
];
