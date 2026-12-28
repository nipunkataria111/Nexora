/** Form checks for the person's benefit; the backend validates everything again. */
import { MICROSOFT_SIGN_IN, parseScopes } from "../api/integrationsApi";
import type {
  AuthTypeDescriptor,
  CatalogTool,
  CredentialValues,
  HeaderEntry,
  IntegrationDescriptor,
  IntegrationFormValues,
  ReviewFormValues,
  ReviewRules,
  ToolDefinitionVersion,
} from "../types";

export type FieldErrors<TValues> = Partial<Record<keyof TValues, string>>;

const MAX_SCOPES = 10;

const MAX_NAME_LENGTH = 120;
const ALIAS_PATTERN = /^[a-z0-9]+(?:[-_][a-z0-9]+)*$/;

function isWebAddress(candidate: string): boolean {
  try {
    return ["http:", "https:"].includes(new URL(candidate).protocol);
  } catch {
    return false;
  }
}

function timeoutError(value: string, maxSeconds: number): string | undefined {
  if (!value.trim()) return undefined;
  const seconds = Number(value);
  if (Number.isInteger(seconds) && seconds >= 1 && seconds <= maxSeconds) return undefined;
  return `Enter whole seconds from 1 to ${maxSeconds}, or leave empty.`;
}

export function validateIntegrationForm(
  values: IntegrationFormValues,
  descriptor: IntegrationDescriptor,
): FieldErrors<IntegrationFormValues> {
  const errors: FieldErrors<IntegrationFormValues> = {};
  const name = values.name.trim();
  if (!name) errors.name = "Enter a name for this integration.";
  else if (name.length > MAX_NAME_LENGTH)
    errors.name = `Use at most ${MAX_NAME_LENGTH} characters.`;
  if (!isWebAddress(values.url.trim())) {
    errors.url = "Enter the server's address, starting with https://.";
  }
  const alias = values.alias.trim();
  if (alias && (alias.length > descriptor.maxAliasLength || !ALIAS_PATTERN.test(alias))) {
    errors.alias = `Use up to ${descriptor.maxAliasLength} lower-case letters and digits, separated by - or _.`;
  }
  const timeout = timeoutError(values.timeoutSeconds, descriptor.maxTimeoutSeconds);
  if (timeout) errors.timeoutSeconds = timeout;
  if (values.authType === MICROSOFT_SIGN_IN) {
    const scopes = parseScopes(values.oauthScopes);
    if (scopes.length === 0) {
      errors.oauthScopes = "Enter at least one scope, e.g. https://mcp.dev.azure.com/.default.";
    } else if (scopes.length > MAX_SCOPES) {
      errors.oauthScopes = `Use at most ${MAX_SCOPES} scopes.`;
    }
  }
  return errors;
}

/** A label inside a sentence: "Token" becomes "token", an acronym such as "API token" stays as it is. */
function inSentence(label: string): string {
  return /^[A-Z]{2}/.test(label) ? label : label.toLowerCase();
}

export function filledHeaders(rows: readonly HeaderEntry[]): HeaderEntry[] {
  return rows.filter((row) => row.name.trim() || row.value);
}

/** The credential to store, or the message saying what is missing. */
export function readCredential(
  authType: AuthTypeDescriptor,
  secrets: Readonly<Record<string, string>>,
  headerRows: readonly HeaderEntry[],
): { credential: CredentialValues } | { error: string } {
  const credential: CredentialValues = {};
  for (const field of authType.fields) {
    if (field.input === "headers") {
      const rows = filledHeaders(headerRows);
      if (rows.length === 0) return { error: "Add at least one header." };
      if (rows.some((row) => !row.name.trim() || !row.value)) {
        return { error: "Every header needs a name and a value." };
      }
      const names = rows.map((row) => row.name.trim().toLowerCase());
      if (new Set(names).size !== names.length) return { error: "Each header can be given once." };
      credential.headers = Object.fromEntries(rows.map((row) => [row.name.trim(), row.value]));
    } else if (field.input === "oauth") {
      return { error: "Sign in with Microsoft instead: nothing is typed for this integration." };
    } else {
      const secret = (secrets[field.name] ?? "").trim();
      if (!secret) return { error: `Enter the ${inSentence(field.label)}.` };
      if (field.name === "token") credential.token = secret;
      else if (field.name === "username") credential.username = secret;
    }
  }
  return { credential };
}

/** A server's claims may only tighten a policy. */
export function claimsDestructive(definition: ToolDefinitionVersion | null): boolean {
  return (
    definition?.annotations.destructiveHint === true && definition.annotations.readOnlyHint !== true
  );
}

export function offeredEffects(rules: ReviewRules, isDestructive: boolean): string[] {
  return isDestructive
    ? rules.effects.filter((effect) => !rules.effectsRefusedForDestructive.includes(effect))
    : rules.effects;
}

export function isApprovalForced(
  rules: ReviewRules,
  effect: string,
  isDestructive: boolean,
): boolean {
  return isDestructive || rules.approvalRequiredEffects.includes(effect);
}

/** The form for a review: the stored policy, otherwise the cautious choices. */
export function initialReviewValues(tool: CatalogTool): ReviewFormValues {
  const policy = tool.policy;
  return {
    effect: policy?.effect ?? "",
    requiresApproval: policy?.requiresApproval ?? true,
    isIdempotent: policy?.isIdempotent ?? false,
    maxRetries: String(policy?.maxRetries ?? 0),
    retryBaseDelaySeconds: policy?.retryBaseDelaySeconds?.toString() ?? "",
    timeoutSeconds: policy?.timeoutSeconds?.toString() ?? "",
    activate: false,
  };
}

export function validateReview(
  values: ReviewFormValues,
  rules: ReviewRules,
  maxTimeoutSeconds: number,
  isDestructive: boolean,
): FieldErrors<ReviewFormValues> {
  const errors: FieldErrors<ReviewFormValues> = {};
  if (!offeredEffects(rules, isDestructive).includes(values.effect)) {
    errors.effect = "Choose what calling this tool does.";
  }
  if (values.isIdempotent) {
    const retries = Number(values.maxRetries || 0);
    if (!Number.isInteger(retries) || retries < 0 || retries > rules.maxRetries) {
      errors.maxRetries = `Enter a whole number from 0 to ${rules.maxRetries}.`;
    } else if (retries > 0) {
      const delay = Number(values.retryBaseDelaySeconds);
      if (!(delay > 0 && delay <= rules.maxRetryDelaySeconds)) {
        errors.retryBaseDelaySeconds = `Enter seconds above 0, up to ${rules.maxRetryDelaySeconds}.`;
      }
    }
  }
  const timeout = timeoutError(values.timeoutSeconds, maxTimeoutSeconds);
  if (timeout) errors.timeoutSeconds = timeout;
  return errors;
}
