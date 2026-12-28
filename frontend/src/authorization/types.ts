import type { ActionId } from "./actions.generated";

export type { ActionId };

/**
 * What a route, navigation item or control needs. It names an ACTION (an identifier generated from the backend's registry), never a role
 * and never a permission: which permissions an action needs, and who holds them, is decided by the backend and answered per user.
 *
 * - `authenticated`: any approved, signed-in user. The backend still enforces project scoping.
 * - `action`: the backend says this user may perform the action (in the active project, for a project action).
 * - `allOf` / `anyOf`: combine requirements. An empty `anyOf` never grants; an empty `allOf` is granted.
 */
export type AccessRequirement =
  | { kind: "authenticated" }
  | { kind: "action"; id: ActionId }
  | { kind: "allOf"; requirements: readonly AccessRequirement[] }
  | { kind: "anyOf"; requirements: readonly AccessRequirement[] };

export const ACCESS = {
  authenticated: { kind: "authenticated" },
} as const satisfies Record<string, AccessRequirement>;

export function requireAction(id: ActionId): AccessRequirement {
  return { kind: "action", id };
}

/** Granted when every one of `requirements` is. */
export function requireAllOf(...requirements: AccessRequirement[]): AccessRequirement {
  return { kind: "allOf", requirements };
}

/** Granted when any one of `requirements` is. */
export function requireAnyOf(...requirements: AccessRequirement[]): AccessRequirement {
  return { kind: "anyOf", requirements };
}

/** Backend decisions for a set of actions: `true` = allowed. An action that is absent is not allowed. */
export type Capabilities = Readonly<Record<string, boolean>>;

export type AuthorizationStatus =
  /** Not requested yet (before sign-in). */
  | "idle"
  | "loading"
  | "ready"
  /** The backend couldn't be asked (network or server error). Never treated as a grant. */
  | "unavailable";

export interface ProjectCapabilities {
  status: "loading" | "ready" | "unavailable";
  actions: Capabilities;
}

/** What the backend has told us the signed-in user may do: platform actions, and project actions per project asked about. */
export interface AuthorizationSnapshot {
  status: AuthorizationStatus;
  platform: Capabilities;
  projects: Readonly<Record<string, ProjectCapabilities>>;
  /** The backend's platform exception: project actions allowed even with no project of one's own (empty for everyone else). */
  implicitProject: Capabilities;
  /** The project that project actions are asked about (the app's active project). `undefined`: the project list isn't known yet. */
  activeProjectId: string | null | undefined;
}

/**
 * - `granted`: allowed.
 * - `denied`: not allowed (or the requirement is unknown: default-deny).
 * - `pending`: the answer is still being fetched.
 * - `unavailable`: the answer couldn't be fetched, so access is not granted.
 */
export type AccessDecision = "granted" | "denied" | "pending" | "unavailable";
