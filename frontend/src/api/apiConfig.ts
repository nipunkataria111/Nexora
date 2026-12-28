interface ApiConfig {
  baseUrl: string;
  isMockApiEnabled: boolean;
  requestTimeoutMs: number;
}

function readEnvValue(rawValue: string | undefined): string {
  return (rawValue ?? "").trim();
}

function resolveApiConfig(): ApiConfig {
  const baseUrl = readEnvValue(import.meta.env.VITE_API_BASE_URL).replace(/\/+$/, "");
  const isMockApiEnabled = readEnvValue(import.meta.env.VITE_ENABLE_MOCK_API) === "true";

  if (import.meta.env.PROD && !baseUrl) {
    throw new Error("VITE_API_BASE_URL is required in production builds.");
  }

  return {
    baseUrl: baseUrl || "/api",
    isMockApiEnabled,
    requestTimeoutMs: 15_000,
  };
}

export const apiConfig: ApiConfig = resolveApiConfig();

/** Absolute URL for an API path; a relative base URL is resolved against the current origin. */
export function buildApiUrl(path: string): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return new URL(`${apiConfig.baseUrl}${normalizedPath}`, window.location.origin).toString();
}
