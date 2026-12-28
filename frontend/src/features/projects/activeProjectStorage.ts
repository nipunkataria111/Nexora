/**
 * Remembers the active project across reloads. Only the project id is stored (no token or PII);
 * storage can be unavailable (private mode, blocked site data), so every access is guarded.
 */
const STORAGE_KEY = "nexus.activeProjectId";

export function readStoredActiveProjectId(): string | null {
  try {
    return window.localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

export function storeActiveProjectId(projectId: string): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, projectId);
  } catch {
    // Not remembered: the next reload falls back to the first project.
  }
}
