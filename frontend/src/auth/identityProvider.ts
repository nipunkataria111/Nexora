import { authConfig } from "./authConfig";

/** Who signed in, as reported by the identity provider (not the backend). */
export interface SignedInIdentity {
  name: string;
  email: string;
}

export interface IdentityProvider {
  /** Restores an existing sign-in (after a redirect or from the provider's SSO session), or null. */
  restoreIdentity: () => Promise<SignedInIdentity | null>;
  signIn: () => Promise<void>;
  signOut: () => Promise<void>;
  /** Drops credentials the backend has rejected (401), so a reload doesn't reuse them. */
  forgetCredentials: () => Promise<void>;
  /** Bearer token for API calls, or null when requests rely on a cookie session. */
  getAccessToken: () => Promise<string | null>;
}

/** Mock mode: the (mock) backend owns the session, so there is nothing to sign in to here. */
const mockIdentityProvider: IdentityProvider = {
  restoreIdentity: () => Promise.resolve({ name: "", email: "" }),
  signIn: () => Promise.resolve(),
  signOut: () => Promise.resolve(),
  forgetCredentials: () => Promise.resolve(),
  getAccessToken: () => Promise.resolve(null),
};

async function loadEntraIdentityProvider(): Promise<IdentityProvider> {
  if (!authConfig.entra) throw new Error("Entra ID is not configured.");
  // Loaded on demand so mock builds don't ship MSAL.
  const { createEntraIdentityProvider } = await import("./entraIdentityProvider");
  return createEntraIdentityProvider(authConfig.entra);
}

async function loadTokenIdentityProvider(): Promise<IdentityProvider> {
  const { tokenIdentityProvider } = await import("./tokenIdentityProvider");
  return tokenIdentityProvider;
}

let providerPromise: Promise<IdentityProvider> | null = null;

export function getIdentityProvider(): Promise<IdentityProvider> {
  if (!providerPromise) {
    if (authConfig.mode === "entra") providerPromise = loadEntraIdentityProvider();
    // The demo sign-in ends with an access token too, so both modes keep it the same way.
    else if (authConfig.mode === "token" || authConfig.mode === "demo")
      providerPromise = loadTokenIdentityProvider();
    else providerPromise = Promise.resolve(mockIdentityProvider);
  }
  return providerPromise;
}

/** Returns a freshly acquired API token for transports such as SignalR. */
export async function getApiAccessToken(): Promise<string> {
  const provider = await getIdentityProvider();
  const token = await provider.getAccessToken();
  if (!token) throw new Error("Your sign-in has expired. Sign in again to follow this run.");
  return token;
}
