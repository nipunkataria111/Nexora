import snapshotJson from "./generated/authz.snapshot.json";

/**
 * The backend's own catalogue, built-in roles and engine decisions, exported from the database by `python -m nexus.authz.export`
 * (GENERATED: a backend test fails if it is stale). Tests read their expectations from here; nothing about roles or permissions is
 * typed by hand in the frontend or its tests.
 */
export interface SnapshotPermission {
  code: string;
  scope: "system" | "project";
  category: string;
  status: string;
  kind: string;
}
export interface SnapshotAction {
  id: string;
  scope: "platform" | "project";
  resourceType: string | null;
  status: string;
  all: string[];
  any: string[];
  foreign: string[];
}
export interface SnapshotRole {
  name: string;
  scope: "system" | "project";
  permissions: string[];
  capabilities: { platform: Record<string, boolean>; project: Record<string, boolean> };
  /** What a holder gets in a project they are NOT a member of (the platform exception), as the backend computes it. */
  implicitProject: Record<string, boolean>;
}
export interface AuthzSnapshot {
  permissions: SnapshotPermission[];
  actions: SnapshotAction[];
  roles: SnapshotRole[];
}

export const SNAPSHOT = snapshotJson as unknown as AuthzSnapshot;
