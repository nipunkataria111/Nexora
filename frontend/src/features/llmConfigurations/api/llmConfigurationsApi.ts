import { apiRequest } from "../../../api/apiClient";
import { notSupported } from "../../../api/backendLimits";
import { fetchAllItems } from "../../../api/pagination";
import { updateVersioned } from "../../../api/versioned";
import { withFieldErrorNames } from "../../../api/remapFieldErrors";
import { AppError } from "../../../errors";
import { asArray, asBoolean, asString, isObject } from "../../../utils/guards";
import {
  type ConnectionTestResult,
  type LlmConfigurationDetail,
  type LlmConfigurationFormValues,
  type LlmConfigurationSummary,
  type LlmProviderDescriptor,
} from "../types";

/** Needs the system permissions `llm_configuration:read` / `llm_configuration:manage`. */
const RESOURCE_PATH = "/admin/llm-configurations";

/** Shown in place of the key: the backend only says whether one is stored (`secretConfigured`). */
export const STORED_API_KEY_PLACEHOLDER = "••••••••••••";

/** Backend request field → form field, so validation errors land on the right input. */
const FORM_FIELD_NAMES = { baseUrl: "endpoint" } as const;

/** Calls that reach the model provider may take longer than ordinary requests. */
const PROVIDER_TIMEOUT_MS = 45_000;

function configurationPath(configurationId: string, suffix = ""): string {
  return `${RESOURCE_PATH}/${encodeURIComponent(configurationId)}${suffix}`;
}

function requireRecord(payload: unknown): Record<string, unknown> {
  if (!isObject(payload) || !asString(payload.id)) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid LLM configuration from the server.");
  }
  return payload;
}

/** Numbers arrive as numbers, except decimals (prices, temperatures), which arrive as text. */
export function readOptionalNumber(value: unknown): number | null {
  const parsed = typeof value === "string" && value.trim() ? Number(value) : value;
  return typeof parsed === "number" && Number.isFinite(parsed) ? parsed : null;
}

/** `LlmConfigurationResponse` → summary. Status and default aren't stored by the backend. */
export function normalizeLlmConfigurationSummary(payload: unknown): LlmConfigurationSummary {
  const record = requireRecord(payload);
  const providerKey = asString(record.provider);
  return {
    id: asString(record.id),
    provider: asString(record.providerDisplayName) || providerKey,
    providerKey,
    endpoint: asString(record.baseUrl),
    status: null,
    isDefault: false,
  };
}

export function normalizeLlmConfigurationDetail(payload: unknown): LlmConfigurationDetail {
  const record = requireRecord(payload);
  return {
    ...normalizeLlmConfigurationSummary(record),
    name: asString(record.name),
    apiKeyHeader: asString(record.apiKeyHeader),
    apiKeyPrefix: asString(record.apiKeyPrefix).trim(),
    maskedApiKey: asBoolean(record.secretConfigured) ? STORED_API_KEY_PLACEHOLDER : "",
    authMode: record.authMode === "optional" ? "optional" : "required",
    requestTimeoutSeconds: readOptionalNumber(record.requestTimeoutSeconds),
  };
}

const TEST_REASON_MESSAGES: Record<string, string> = {
  unreachable:
    "The server couldn't be reached. Check that it is running and the endpoint is right.",
  dns_failure: "The endpoint's host name couldn't be resolved.",
  timeout: "The provider didn't answer in time.",
  auth_failed: "The provider refused the credentials.",
  not_found: "The endpoint answered, but the model listing wasn't found there.",
  rate_limited: "The provider is rate limiting requests.",
  rejected: "The provider rejected the request.",
  upstream_error: "The provider reported an internal error.",
};

/** A categorized reason, never upstream text. `egress_denied:<reason>` names the network rule that refused it. */
export function describeTestReason(reason: string): string {
  if (reason.startsWith("egress_denied:")) {
    const rule = reason.slice("egress_denied:".length);
    return `The server's network policy blocks this endpoint (${rule}). An operator must allow it (EGRESS_ALLOWED_HOSTS or EGRESS_MODEL_PRIVATE_ENDPOINTS).`;
  }
  return TEST_REASON_MESSAGES[reason] ?? `The connection failed (${reason}).`;
}

/** A connection test (`{ ok, latencyMs, statusClass, reason?, modelCount? }`) → result. */
export function normalizeConnectionTestResult(payload: unknown): ConnectionTestResult {
  if (!isObject(payload) || typeof payload.ok !== "boolean") {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid connection test result.");
  }
  const reason = asString(payload.reason);
  return {
    hasPassed: payload.ok,
    message: payload.ok
      ? ""
      : reason
        ? describeTestReason(reason)
        : `The provider didn't accept the request (${asString(payload.statusClass)}).`,
    providerStatusCode: null,
  };
}

export type LlmProvider = "openai_compatible" | "anthropic" | "azure_openai" | "ollama";

/**
 * Configurations saved before the provider list existed may hold free text. Only used to READ such
 * legacy values; new saves send the registry key chosen in the form.
 */
export function toBackendProvider(provider: string): LlmProvider {
  const text = provider.toLowerCase();
  if (text === "ollama" || text.includes("ollama")) return "ollama";
  if (text.includes("anthropic") || text.includes("claude")) return "anthropic";
  if (text.includes("azure")) return "azure_openai";
  return "openai_compatible";
}

let providersRequest: Promise<LlmProviderDescriptor[]> | null = null;

function normalizeProvider(payload: unknown): LlmProviderDescriptor | null {
  if (!isObject(payload) || !asString(payload.key)) return null;
  const hosting = asString(payload.hosting);
  return {
    key: asString(payload.key),
    displayName: asString(payload.displayName) || asString(payload.key),
    hosting:
      hosting === "self_hosted" || hosting === "cloud_or_self_hosted"
        ? hosting
        : ("cloud" as const),
    auth: payload.auth === "optional" ? "optional" : "required",
    defaultBaseUrl: asString(payload.defaultBaseUrl) || null,
    allowHttp: payload.allowHttp === true,
    requiresModelsPath: payload.requiresModelsPath === true,
    generationOptions: asArray(payload.generationOptions).map((option) => asString(option)),
    requiresContextBudget: payload.requiresContextBudget === true,
  };
}

/** The backend's provider registry; read once per session (it only changes with a deployment). */
export function fetchLlmProviders(): Promise<LlmProviderDescriptor[]> {
  providersRequest ??= apiRequest("/llm-providers")
    .then((payload) =>
      asArray(payload)
        .map(normalizeProvider)
        .filter((provider): provider is LlmProviderDescriptor => provider !== null),
    )
    .catch((loadError: unknown) => {
      providersRequest = null; // a failed read is retried next time
      throw loadError;
    });
  return providersRequest;
}

/**
 * The connection fields a save sends. A blank header or prefix means "the provider's usual one";
 * the backend uses the prefix exactly as sent, so a word such as "Bearer" gets its space.
 */
function buildConnectionPayload(formValues: LlmConfigurationFormValues) {
  const trimmedApiKey = formValues.apiKey.trim();
  const prefix = formValues.apiKeyPrefix.trim();
  const timeout = formValues.requestTimeoutSeconds.trim();
  return {
    baseUrl: formValues.endpoint.trim().replace(/\/+$/, ""),
    // Omitted when blank so editing never overwrites the stored key with "".
    ...(trimmedApiKey && formValues.requiresAuth ? { apiKey: trimmedApiKey } : {}),
    apiKeyHeader: formValues.apiKeyHeader.trim() || null,
    apiKeyPrefix: prefix ? `${prefix} ` : null,
    requestTimeoutSeconds: timeout ? Number(timeout) : null,
  };
}

/** The body of an update (`PATCH`); a configuration's provider can't be changed. */
export function buildLlmConfigurationPayload(formValues: LlmConfigurationFormValues) {
  return { name: formValues.name.trim(), ...buildConnectionPayload(formValues) };
}

export async function fetchLlmConfigurations(): Promise<LlmConfigurationSummary[]> {
  return (await fetchAllItems(RESOURCE_PATH)).map(normalizeLlmConfigurationSummary);
}

export async function fetchLlmConfigurationDetail(
  configurationId: string,
): Promise<LlmConfigurationDetail> {
  return normalizeLlmConfigurationDetail(await apiRequest(configurationPath(configurationId)));
}

export async function createLlmConfiguration(
  formValues: LlmConfigurationFormValues,
): Promise<LlmConfigurationDetail> {
  const payload = await withFieldErrorNames(
    apiRequest(RESOURCE_PATH, {
      method: "POST",
      body: { ...buildLlmConfigurationPayload(formValues), provider: formValues.provider },
    }),
    FORM_FIELD_NAMES,
  );
  const detail = normalizeLlmConfigurationDetail(payload);
  return detail;
}

export async function updateLlmConfiguration(
  existingDetail: LlmConfigurationDetail,
  formValues: LlmConfigurationFormValues,
): Promise<LlmConfigurationDetail> {
  if (formValues.provider !== existingDetail.providerKey) {
    throw notSupported("Changing a configuration's provider");
  }
  // Turning authentication off on a provider where it is optional removes the stored key.
  const removesKey =
    existingDetail.authMode === "optional" &&
    !formValues.requiresAuth &&
    existingDetail.maskedApiKey !== "";
  const payload = await withFieldErrorNames(
    updateVersioned(configurationPath(existingDetail.id), {
      ...buildLlmConfigurationPayload(formValues),
      ...(removesKey ? { apiKey: null } : {}),
    }),
    FORM_FIELD_NAMES,
  );
  return normalizeLlmConfigurationDetail(payload);
}

export async function deleteLlmConfiguration(configurationId: string): Promise<void> {
  await apiRequest(configurationPath(configurationId), { method: "DELETE" });
}

/**
 * The backend only tests saved configurations (it never sends a key it hasn't stored), so unsaved
 * connection details can't be tried: saving comes first.
 */
export async function testLlmConnectionDraft(
  formValues: LlmConfigurationFormValues,
  existingConfigurationId: string | null,
): Promise<ConnectionTestResult> {
  if (existingConfigurationId && !formValues.apiKey.trim()) {
    return testSavedLlmConnection(existingConfigurationId);
  }
  return {
    hasPassed: false,
    message: "Only a saved configuration can be tested. Save it first, then test the connection.",
    providerStatusCode: null,
  };
}

export async function testSavedLlmConnection(
  configurationId: string,
): Promise<ConnectionTestResult> {
  const payload = await apiRequest(configurationPath(configurationId, "/test"), {
    method: "POST",
    timeoutMs: PROVIDER_TIMEOUT_MS,
  });
  return normalizeConnectionTestResult(payload);
}
