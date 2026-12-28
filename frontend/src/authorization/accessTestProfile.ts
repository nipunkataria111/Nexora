/**
 * A local-only persona used to preview the UI as one project role. The role's decisions come from the backend (`POST /authz/simulate`), so
 * the preview shows exactly what the registry says that role may do; nothing about roles or permissions is stored or decided here.
 */
export type AccessTestProfile =
  | { kind: "administrator" }
  | {
      kind: "project-role";
      projectId: string;
      projectName: string;
      roleName: string;
      /** The backend's decisions for a holder of this role: action id → allowed. */
      actions: Record<string, boolean>;
    };

const STORAGE_KEY = "nexora.accessTestProfile";

export function readAccessTestProfile(): AccessTestProfile | null {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const value: unknown = JSON.parse(raw);
    if (typeof value !== "object" || value === null || !("kind" in value)) return null;
    if (value.kind === "administrator") return { kind: "administrator" };
    if (
      value.kind === "project-role" &&
      "projectId" in value &&
      typeof value.projectId === "string" &&
      "projectName" in value &&
      typeof value.projectName === "string" &&
      "roleName" in value &&
      typeof value.roleName === "string" &&
      "actions" in value &&
      typeof value.actions === "object" &&
      value.actions !== null
    )
      return {
        kind: "project-role",
        projectId: value.projectId,
        projectName: value.projectName,
        roleName: value.roleName,
        actions: Object.fromEntries(
          Object.entries(value.actions).map(([id, allowed]) => [id, allowed === true]),
        ),
      };
    return null;
  } catch {
    return null;
  }
}

export function storeAccessTestProfile(profile: AccessTestProfile): void {
  try {
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(profile));
  } catch {
    /* tab only */
  }
}

export function clearAccessTestProfile(): void {
  try {
    window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    /* tab only */
  }
}
