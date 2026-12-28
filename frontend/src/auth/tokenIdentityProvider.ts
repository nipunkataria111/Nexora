import type { IdentityProvider, SignedInIdentity } from "./identityProvider";

/**
 * Sign-in with an access token pasted from the backend's `/auth/login`, used locally and on the
 * deployed Dev site. The payload is read for display (name, expiry) only. The backend verifies
 * the signature.
 *
 * Deliberate exception to CODING_STANDARDS §6.1: the token is kept in `sessionStorage` so a
 * reload doesn't sign the user out. Running it on the deployed Dev site is an accepted, Dev-only
 * risk (decided 2026-11-05): any script on the page could read the token. Never enable token mode
 * for a production environment. The token is scoped to this tab, and it is dropped when it
 * expires or the backend rejects it. Entra mode keeps tokens in memory as the standard requires.
 */

export interface PastedToken {
  rawToken: string;
  identity: SignedInIdentity;
  /** Milliseconds since epoch; null when the token has no `exp` claim. */
  expiresAt: number | null;
}

export class InvalidTokenError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "InvalidTokenError";
  }
}

function readStringClaim(claims: Record<string, unknown>, claimName: string): string {
  const claimValue = claims[claimName];
  return typeof claimValue === "string" ? claimValue : "";
}

function decodeBase64Url(segment: string): string {
  const base64 = segment.replace(/-/g, "+").replace(/_/g, "/");
  const padded = base64.padEnd(base64.length + ((4 - (base64.length % 4)) % 4), "=");
  const binary = atob(padded);
  const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

/** Validates the shape and expiry of a pasted JWT. Accepts an optional "Bearer " prefix. */
export function parsePastedToken(input: string, now: number = Date.now()): PastedToken {
  const rawToken = input.trim().replace(/^Bearer\s+/i, "");
  const segments = rawToken.split(".");
  if (segments.length !== 3 || segments.some((segment) => !segment)) {
    throw new InvalidTokenError("That doesn't look like an access token. Paste the whole token.");
  }

  let claims: Record<string, unknown>;
  try {
    const parsedPayload: unknown = JSON.parse(decodeBase64Url(segments[1]));
    if (typeof parsedPayload !== "object" || parsedPayload === null) throw new Error();
    claims = parsedPayload as Record<string, unknown>;
  } catch {
    throw new InvalidTokenError("That doesn't look like an access token. Paste the whole token.");
  }

  const expiresAt = typeof claims.exp === "number" ? claims.exp * 1000 : null;
  if (expiresAt !== null && expiresAt <= now) {
    throw new InvalidTokenError("This token has expired. Get a new one and paste it again.");
  }

  const email =
    readStringClaim(claims, "preferred_username") ||
    readStringClaim(claims, "upn") ||
    readStringClaim(claims, "email");
  return { rawToken, identity: { name: readStringClaim(claims, "name"), email }, expiresAt };
}

const STORAGE_KEY = "nexus.devAccessToken";

// Storage can be unavailable (private mode, blocked site data); sign-in then lasts until reload.
function writeStoredToken(rawToken: string | null): void {
  try {
    if (rawToken) window.sessionStorage.setItem(STORAGE_KEY, rawToken);
    else window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // Ignored on purpose: see above.
  }
}

function readStoredToken(): PastedToken | null {
  try {
    const storedToken = window.sessionStorage.getItem(STORAGE_KEY);
    return storedToken ? parsePastedToken(storedToken) : null;
  } catch {
    writeStoredToken(null);
    return null;
  }
}

let currentToken: PastedToken | null = readStoredToken();

function clearToken(): void {
  currentToken = null;
  writeStoredToken(null);
}

function readValidToken(): PastedToken | null {
  if (currentToken?.expiresAt != null && currentToken.expiresAt <= Date.now()) clearToken();
  return currentToken;
}

/** Stores a pasted token for this tab; throws `InvalidTokenError` when it can't be used. */
export function acceptPastedToken(input: string): void {
  currentToken = parsePastedToken(input);
  writeStoredToken(currentToken.rawToken);
}

export const tokenIdentityProvider: IdentityProvider = {
  restoreIdentity: () => Promise.resolve(readValidToken()?.identity ?? null),
  // The sign-in page collects the token; there is no provider UI to open.
  signIn: () => Promise.resolve(),
  signOut: () => {
    clearToken();
    return Promise.resolve();
  },
  forgetCredentials: async () => clearToken(),
  getAccessToken: () => Promise.resolve(readValidToken()?.rawToken ?? null),
};
