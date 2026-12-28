import type { AccessDecision, AccessRequirement, AuthorizationSnapshot } from "./types";

/** One action, as the backend answered it. A platform action is answered once; a project action per project (the active one). */
function decideAction(id: string, snapshot: AuthorizationSnapshot): AccessDecision {
  if (id in snapshot.platform) return snapshot.platform[id] ? "granted" : "denied";
  // Not a platform action: it is a project action, answered for the active project.
  const projectId = snapshot.activeProjectId;
  if (projectId === undefined) return "pending"; // which project we are in isn't known yet
  // No project of one's own: only what the backend grants regardless of membership (nothing, except to a platform administrator).
  if (!projectId) return snapshot.implicitProject[id] === true ? "granted" : "denied";
  const project = snapshot.projects[projectId];
  if (!project || project.status === "loading") return "pending";
  if (project.status === "unavailable") return "unavailable";
  return project.actions[id] === true ? "granted" : "denied";
}

/** Combines decisions without ever turning a "don't know yet" into a grant. */
function combine(mode: "all" | "any", decisions: readonly AccessDecision[]): AccessDecision {
  const winning: AccessDecision = mode === "all" ? "denied" : "granted";
  if (decisions.includes(winning)) return winning;
  if (decisions.includes("unavailable")) return "unavailable";
  if (decisions.includes("pending")) return "pending";
  return mode === "all" ? "granted" : "denied";
}

function decide(requirement: AccessRequirement, snapshot: AuthorizationSnapshot): AccessDecision {
  switch (requirement.kind) {
    case "authenticated":
      return "granted";
    case "action":
      return decideAction(requirement.id, snapshot);
    case "allOf":
      return combine(
        "all",
        requirement.requirements.map((child) => decide(child, snapshot)),
      );
    case "anyOf":
      return combine(
        "any",
        requirement.requirements.map((child) => decide(child, snapshot)),
      );
    default:
      // A requirement this build doesn't understand (e.g. from stale config) never grants.
      return "denied";
  }
}

/**
 * The single place access is shown. It holds NO knowledge of roles or permissions: it reads the backend's answer for the action and is
 * default-deny for anything it doesn't recognise or hasn't been told yet.
 *
 * This is a UX decision only. The backend authorizes every request independently and is the final authority.
 */
export function evaluateAccess(
  requirement: AccessRequirement,
  snapshot: AuthorizationSnapshot,
  isAuthenticated: boolean,
): AccessDecision {
  if (!isAuthenticated) return "denied";
  if (requirement.kind === "authenticated") return "granted";
  if (snapshot.status === "idle" || snapshot.status === "loading") return "pending";
  if (snapshot.status === "unavailable") return "unavailable";
  return decide(requirement, snapshot);
}
