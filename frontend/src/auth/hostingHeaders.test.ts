import { describe, expect, it } from "vitest";
import staticWebAppConfigSource from "../../public/staticwebapp.config.json?raw";
import { isObject } from "../utils/guards";

function readGlobalHeaders(): Record<string, unknown> {
  const config: unknown = JSON.parse(staticWebAppConfigSource);
  const headers = isObject(config) ? config.globalHeaders : undefined;

  if (!isObject(headers)) {
    throw new Error("staticwebapp.config.json has no globalHeaders.");
  }

  return headers;
}

describe("hosting security headers (staticwebapp.config.json)", () => {
  it("allows same-origin framing for MSAL silent sign-in", () => {
    const headers = readGlobalHeaders();
    const csp = String(headers["Content-Security-Policy"] ?? "");

    expect(headers["X-Frame-Options"]).toBe("SAMEORIGIN");
    expect(csp).toContain("frame-ancestors 'self'");
  });

  it("does not allow framing by external origins", () => {
    const headers = readGlobalHeaders();
    const csp = String(headers["Content-Security-Policy"] ?? "");

    const frameAncestorsDirective = csp
      .split(";")
      .map((directive) => directive.trim())
      .find((directive) => directive.toLowerCase().startsWith("frame-ancestors "));

    expect(frameAncestorsDirective).toBeDefined();
    expect(frameAncestorsDirective).toBe("frame-ancestors 'self'");
    expect(headers["X-Frame-Options"]).toBe("SAMEORIGIN");
  });
});
