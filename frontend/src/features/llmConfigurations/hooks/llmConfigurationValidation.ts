import type {
  LlmConfigurationFormField,
  LlmConfigurationFormValues,
  LlmProviderDescriptor,
} from "../types";

export const MIN_API_KEY_LENGTH = 8;
export const MAX_PROVIDER_LENGTH = 100;
export const MAX_NAME_LENGTH = 100;
export const MAX_HEADER_LENGTH = 100;
export const MAX_REQUEST_TIMEOUT_SECONDS = 3600;

export type LlmConfigurationFieldErrors = Partial<Record<LlmConfigurationFormField, string>>;

interface ValidationOptions {
  /** Editing keeps the stored key when the field is left blank. */
  isApiKeyRequired: boolean;
  /** The chosen provider's rules; null while the provider list is loading or unknown. */
  provider?: LlmProviderDescriptor | null;
}

function urlProtocol(candidateUrl: string): string | null {
  try {
    return new URL(candidateUrl).protocol;
  } catch {
    return null;
  }
}

/**
 * Client-side validation is for UX only — the backend validates independently (and its network policy
 * decides whether the endpoint can actually be reached).
 */
export function validateLlmConfigurationForm(
  formValues: LlmConfigurationFormValues,
  { isApiKeyRequired, provider = null }: ValidationOptions,
): LlmConfigurationFieldErrors {
  const fieldErrors: LlmConfigurationFieldErrors = {};
  const trimmedEndpoint = formValues.endpoint.trim();
  const trimmedApiKey = formValues.apiKey.trim();
  const keyOptional = provider?.auth === "optional";

  if (!formValues.name.trim()) {
    fieldErrors.name = "Enter a name for this configuration.";
  } else if (formValues.name.trim().length > MAX_NAME_LENGTH) {
    fieldErrors.name = `Keep the name under ${MAX_NAME_LENGTH} characters.`;
  }
  if (/\s/.test(formValues.apiKeyHeader.trim())) {
    fieldErrors.apiKeyHeader = "Header names can't contain spaces.";
  }
  if (!formValues.provider.trim()) {
    fieldErrors.provider = "Choose the provider.";
  } else if (formValues.provider.trim().length > MAX_PROVIDER_LENGTH) {
    fieldErrors.provider = `Keep the provider under ${MAX_PROVIDER_LENGTH} characters.`;
  }
  const protocol = trimmedEndpoint ? urlProtocol(trimmedEndpoint) : null;
  if (!trimmedEndpoint) {
    fieldErrors.endpoint = "Enter the API endpoint.";
  } else if (provider?.allowHttp) {
    if (protocol !== "https:" && protocol !== "http:") {
      fieldErrors.endpoint = "Enter a valid http:// or https:// URL.";
    }
  } else if (protocol !== "https:") {
    fieldErrors.endpoint = "Enter a valid https:// URL.";
  }
  // A key is needed for providers that always authenticate, or when "Requires authentication" is on.
  const needsKey = keyOptional ? formValues.requiresAuth && isApiKeyRequired : isApiKeyRequired;
  if (needsKey && !trimmedApiKey) {
    fieldErrors.apiKey = "Enter the API key.";
  } else if (trimmedApiKey && trimmedApiKey.length < MIN_API_KEY_LENGTH) {
    fieldErrors.apiKey = `API keys are at least ${MIN_API_KEY_LENGTH} characters.`;
  }
  const timeout = formValues.requestTimeoutSeconds.trim();
  if (timeout) {
    const seconds = Number(timeout);
    if (!Number.isSafeInteger(seconds) || seconds < 1 || seconds > MAX_REQUEST_TIMEOUT_SECONDS) {
      fieldErrors.requestTimeoutSeconds = `Enter a whole number of seconds between 1 and ${MAX_REQUEST_TIMEOUT_SECONDS}.`;
    }
  }
  return fieldErrors;
}
