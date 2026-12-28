import { afterEach, describe, expect, it, vi } from "vitest";
import { InvalidTokenError, parsePastedToken } from "./tokenIdentityProvider";

function encodeSegment(value: object): string {
  return btoa(JSON.stringify(value)).replace(/=+$/, "").replace(/\+/g, "-").replace(/\//g, "_");
}

function buildToken(claims: object): string {
  return `${encodeSegment({ alg: "RS256", typ: "JWT" })}.${encodeSegment(claims)}.signature`;
}

const NOW = Date.UTC(2026, 9, 26, 12, 0, 0);
const IN_ONE_HOUR = NOW / 1000 + 3600;

describe("parsePastedToken", () => {
  it("reads the name, email and expiry, accepting a Bearer prefix and whitespace", () => {
    const token = buildToken({
      name: "Sam Carter",
      upn: "Sam.Carter@example.com",
      exp: IN_ONE_HOUR,
    });
    expect(parsePastedToken(`  Bearer ${token}\n`, NOW)).toEqual({
      rawToken: token,
      identity: { name: "Sam Carter", email: "Sam.Carter@example.com" },
      expiresAt: IN_ONE_HOUR * 1000,
    });
  });

  it("rejects text that isn't a JWT", () => {
    expect(() => parsePastedToken("not-a-token", NOW)).toThrow(InvalidTokenError);
    expect(() => parsePastedToken("a.%%%.c", NOW)).toThrow(InvalidTokenError);
  });

  it("rejects an expired token", () => {
    const expiredToken = buildToken({ name: "N", exp: NOW / 1000 - 1 });
    expect(() => parsePastedToken(expiredToken, NOW)).toThrow(
      "This token has expired. Get a new one and paste it again.",
    );
  });
});

describe("tokenIdentityProvider across reloads", () => {
  afterEach(() => window.sessionStorage.clear());

  it("restores a pasted token after a reload, and forgets it once the backend rejects it", async () => {
    const token = buildToken({
      name: "Sam Carter",
      upn: "n@t.com",
      exp: Date.now() / 1000 + 3600,
    });
    const firstLoad = await import("./tokenIdentityProvider");
    firstLoad.acceptPastedToken(token);

    vi.resetModules();
    const afterReload = await import("./tokenIdentityProvider");
    await expect(afterReload.tokenIdentityProvider.getAccessToken()).resolves.toBe(token);
    await expect(afterReload.tokenIdentityProvider.restoreIdentity()).resolves.toEqual({
      name: "Sam Carter",
      email: "n@t.com",
    });

    afterReload.tokenIdentityProvider.forgetCredentials();
    vi.resetModules();
    const afterRejection = await import("./tokenIdentityProvider");
    await expect(afterRejection.tokenIdentityProvider.restoreIdentity()).resolves.toBeNull();
  });
});
