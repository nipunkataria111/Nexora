import {
  BrowserCacheLocation,
  InteractionRequiredAuthError,
  PublicClientApplication,
  type AccountInfo,
} from "@azure/msal-browser";
import { reportError, toAppError } from "../errors";
import type { EntraConfig } from "./authConfig";
import type { IdentityProvider, SignedInIdentity } from "./identityProvider";

function toIdentity(account: AccountInfo): SignedInIdentity {
  return { name: account.name ?? "", email: account.username };
}

/**
 * Entra ID sign-in for the SPA: Authorization Code flow with PKCE via MSAL.
 * Tokens live in memory only (CODING_STANDARDS §6.1), which rules out MSAL's redirect flow, so
 * sign-in uses a popup. A reload restores the sign-in silently from the Entra SSO session, or
 * falls back to the sign-in page. The popup and silent frame return through the redirect URI,
 * where `main.tsx` runs MSAL's redirect bridge instead of the app.
 */
export async function createEntraIdentityProvider(
  entraConfig: EntraConfig,
): Promise<IdentityProvider> {
  const msalClient = new PublicClientApplication({
    auth: {
      clientId: entraConfig.clientId,
      authority: entraConfig.authority,
      redirectUri: window.location.origin,
      postLogoutRedirectUri: window.location.origin,
    },
    cache: { cacheLocation: BrowserCacheLocation.MemoryStorage },
  });
  await msalClient.initialize();
  const scopes = [entraConfig.apiScope];

  async function restoreIdentity(): Promise<SignedInIdentity | null> {
    const account = msalClient.getActiveAccount() ?? msalClient.getAllAccounts()[0] ?? null;
    if (account) {
      msalClient.setActiveAccount(account);
      return toIdentity(account);
    }
    try {
      const silentResult = await msalClient.ssoSilent({ scopes });
      msalClient.setActiveAccount(silentResult.account);
      return toIdentity(silentResult.account);
    } catch {
      // No reusable Entra session (or third-party cookies blocked): the user signs in explicitly.
      return null;
    }
  }

  async function getAccessToken(): Promise<string | null> {
    const account = msalClient.getActiveAccount();
    if (!account) return null;
    try {
      const tokenResult = await msalClient.acquireTokenSilent({ scopes, account });
      return tokenResult.accessToken;
    } catch (tokenError) {
      if (!(tokenError instanceof InteractionRequiredAuthError)) {
        reportError(toAppError(tokenError), { action: "auth/acquireTokenSilent" });
      }
      // The request goes out without a token; the resulting 401 sends the user to sign-in.
      return null;
    }
  }

  async function forgetCredentials(): Promise<void> {
    const account = msalClient.getActiveAccount();
    msalClient.setActiveAccount(null);
    // A backend 401 means this cached account must not silently restore the rejected session.
    await msalClient.clearCache({ account });
  }

  return {
    restoreIdentity,
    signIn: async () => {
      const signInResult = await msalClient.loginPopup({ scopes });
      msalClient.setActiveAccount(signInResult.account);
    },
    signOut: async () => {
      const account = msalClient.getActiveAccount();
      msalClient.setActiveAccount(null);
      // Clear this app's cached account without opening a second Microsoft interaction popup.
      await msalClient.clearCache({ account });
    },
    // MSAL renews tokens silently when possible; after a rejected token, require explicit sign-in.
    forgetCredentials,
    getAccessToken,
  };
}
