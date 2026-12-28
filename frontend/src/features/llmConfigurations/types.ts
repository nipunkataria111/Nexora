export const LLM_CONNECTION_STATUSES = ["connected", "needs_attention", "disconnected"] as const;
export type LlmConnectionStatus = (typeof LLM_CONNECTION_STATUSES)[number];

/**
 * Model name, display name and environment are chosen per agent, not here —
 * an LLM configuration is only the provider connection.
 */
export interface LlmConfigurationSummary {
  id: string;
  /** Shown name of the provider, e.g. "Ollama" (falls back to the backend key for unknown providers). */
  provider: string;
  /** Backend provider key from the provider registry, e.g. "ollama". */
  providerKey: string;
  endpoint: string;
  /** The backend doesn't store connection health: null until tested in this session ("—"). */
  status: LlmConnectionStatus | null;
  /** Not provided by the backend yet; always false. */
  isDefault: boolean;
}

export interface LlmConfigurationDetail extends LlmConfigurationSummary {
  name: string;
  apiKeyHeader: string;
  apiKeyPrefix: string;
  /** Placeholder derived from the backend's `hasApiKey`; raw keys never reach the client. */
  maskedApiKey: string;
  /** "required" (cloud providers) or "optional" (e.g. a local Ollama). */
  authMode: "required" | "optional";
  /** Per-connection model timeout in seconds; null = the server default. */
  requestTimeoutSeconds: number | null;
}

export interface ConnectionTestResult {
  hasPassed: boolean;
  /** Backend explanation, e.g. "Unauthorized"; empty when it sends none. */
  message: string;
  /** HTTP status the provider returned, when the backend reports it. */
  providerStatusCode: number | null;
}

export interface LlmConfigurationFormValues {
  name: string;
  /** Provider registry key, e.g. "anthropic" or "ollama" (legacy free text is mapped when read). */
  provider: string;
  endpoint: string;
  /** Header the key is sent in, e.g. "api-key"; empty uses the backend's default. */
  apiKeyHeader: string;
  /** Text before the key, e.g. "Bearer"; empty means none. */
  apiKeyPrefix: string;
  apiKey: string;
  /** Only for providers whose authentication is optional (Ollama behind a proxy or hosted). */
  requiresAuth: boolean;
  /** Optional per-connection timeout in seconds, kept as text while editing. */
  requestTimeoutSeconds: string;
}

export type LlmConfigurationFormField = Exclude<keyof LlmConfigurationFormValues, "requiresAuth">;

/** `GET /llm-providers`: the backend's provider registry (the ONE list of providers). */
export interface LlmProviderDescriptor {
  key: string;
  displayName: string;
  hosting: "cloud" | "self_hosted" | "cloud_or_self_hosted";
  auth: "required" | "optional";
  defaultBaseUrl: string | null;
  allowHttp: boolean;
  requiresModelsPath: boolean;
  generationOptions: string[];
  /** The agent's context budget becomes the provider's runtime window (Ollama num_ctx), so agents must set one. */
  requiresContextBudget: boolean;
}
