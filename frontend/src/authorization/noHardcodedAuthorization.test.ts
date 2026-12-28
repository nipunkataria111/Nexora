import { describe, expect, it } from "vitest";
import { SNAPSHOT } from "../test/authzSnapshot";

/**
 * "No hardcoding", checked mechanically. The forbidden strings are not typed here: they are every role name and every permission code the
 * backend's database has (from its exported snapshot). None may appear in application source, so no screen can decide anything by a role
 * name or a permission code. Generated files and tests are exempt (tests read the backend's data; generated files ARE the backend's data).
 */
// every source file of the app, as text (Vite reads them; no file-system API needed)
const SOURCES = import.meta.glob<string>("../**/*.{ts,tsx}", {
  query: "?raw",
  import: "default",
  eager: true,
});
const EXEMPT = [/\.test\.tsx?$/, /\.generated\.ts$/, /^\.\.\/test\//, /\.d\.ts$/];

/** Everything but comments, so documentation may still talk about a role while code may not. */
function code(text: string): string {
  return text.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:])\/\/.*$/gm, "$1");
}

describe("application source", () => {
  const files = Object.keys(SOURCES).filter(
    (path) => !EXEMPT.some((pattern) => pattern.test(path)),
  );
  const roleNames = SNAPSHOT.roles.map((role) => role.name);
  const permissionCodes = SNAPSHOT.permissions.map((permission) => permission.code);

  it("has files to scan, and a backend vocabulary to scan for", () => {
    expect(files.length).toBeGreaterThan(100);
    expect(roleNames.length).toBeGreaterThanOrEqual(8);
    expect(permissionCodes.length).toBeGreaterThanOrEqual(50);
  });

  it("never names a role the backend defines", () => {
    const hits: string[] = [];
    for (const file of files) {
      const text = code(SOURCES[file]);
      for (const name of roleNames)
        if (new RegExp(`["'\`]${name}["'\`]`).test(text)) hits.push(`${file}: "${name}"`);
    }
    expect(hits).toEqual([]);
  });

  it("never names a permission code the backend defines", () => {
    const hits: string[] = [];
    for (const file of files) {
      const text = code(SOURCES[file]);
      for (const permission of permissionCodes)
        if (text.includes(`"${permission}"`) || text.includes(`'${permission}'`))
          hits.push(`${file}: "${permission}"`);
    }
    expect(hits).toEqual([]);
  });

  it("holds no 'administrator' shortcut or wildcard in the access logic", () => {
    // Vite keys files relative to this test's folder
    const logic = [
      "./evaluateAccess.ts",
      "./types.ts",
      "./useAuthorization.ts",
      "./authorizationSlice.ts",
    ];
    for (const file of logic) {
      expect(SOURCES[file], file).toBeDefined();
      const text = code(SOURCES[file]);
      expect(text, file).not.toMatch(/isAdministrator|isSystemAdmin|WILDCARD|["']\*["']/);
    }
  });
});
