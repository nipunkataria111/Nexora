/**
 * - `mock`: the mock API owns the session.
 * - `entra`: Microsoft Entra ID sign-in through MSAL.
 * - `demo`: one click signs in as the backend's demo user (AUTH_MODE=local-dev, local development only).
 * - `token`: paste an access token from the backend's `/auth/login` (local development only).
 */
export type AuthMode = "mock" | "entra" | "token" | "demo";

const AUTH_MODES: readonly AuthMode[] = ["mock", "entra", "token", "demo"];

export interface EntraConfig {
  clientId: string;
  authority: string;
  /** Delegated scope the backend accepts, e.g. `api://<app-id>/access_as_user`. */
  apiScope: string;
}

interface AuthConfig {
  mode: AuthMode;
  enableAccessTestMode: boolean;
  entra: EntraConfig | null;
  /** Token mode: the backend page that issues a token (opened in a new tab). */
  tokenLoginUrl: string;
}

function readEnvValue(rawValue: string | undefined): string {
  return (rawValue ?? "").trim();
}

function resolveAuthConfig(): AuthConfig {
  const requestedMode = readEnvValue(import.meta.env.VITE_AUTH_MODE);
  // Deployed bundles always use Microsoft sign-in, even if a stale pipeline variable says token.
  const mode = import.meta.env.PROD
    ? "entra"
    : (AUTH_MODES.find((candidate) => candidate === requestedMode) ?? "mock");
  const enableAccessTestMode =
    import.meta.env.DEV && readEnvValue(import.meta.env.VITE_ENABLE_ACCESS_TEST_MODE) === "true";
  if (mode === "mock") return { mode, enableAccessTestMode: false, entra: null, tokenLoginUrl: "" };
  if (mode === "demo") return { mode, enableAccessTestMode, entra: null, tokenLoginUrl: "" };
  if (mode === "token") {
    return {
      mode,
      enableAccessTestMode,
      entra: null,
      tokenLoginUrl: readEnvValue(import.meta.env.VITE_TOKEN_LOGIN_URL),
    };
  }

  const clientId = readEnvValue(import.meta.env.VITE_ENTRA_CLIENT_ID);
  const tenantId = readEnvValue(import.meta.env.VITE_ENTRA_TENANT_ID);
  const apiScope = readEnvValue(import.meta.env.VITE_ENTRA_API_SCOPE);
  if (!clientId || !tenantId || !apiScope) {
    throw new Error(
      "VITE_ENTRA_CLIENT_ID, VITE_ENTRA_TENANT_ID and VITE_ENTRA_API_SCOPE are required when VITE_AUTH_MODE=entra.",
    );
  }
  return {
    mode,
    enableAccessTestMode,
    entra: {
      clientId,
      authority: `https://login.microsoftonline.com/${tenantId}`,
      apiScope,
    },
    tokenLoginUrl: "",
  };
}

export const authConfig: AuthConfig = resolveAuthConfig();
