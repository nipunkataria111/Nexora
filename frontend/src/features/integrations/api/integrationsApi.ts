import { apiRequest } from "../../../api/apiClient";
import { AppError } from "../../../errors";
import { asArray, asBoolean, asEnum, asNumber, asString, isObject } from "../../../utils/guards";
import {
  CATALOG_TOOL_STATUSES,
  INTEGRATION_STATES,
  type AuthFieldDescriptor,
  type AuthTypeDescriptor,
  type CatalogTool,
  type ConnectionTestResult,
  type CredentialValues,
  type Integration,
  type IntegrationDescriptor,
  type IntegrationFormValues,
  type ReviewFormValues,
  type SyncResult,
  type ToolDefinitionVersion,
  type ToolPolicy,
} from "../types";

/** The authentication type whose credential is a Microsoft sign-in rather than a typed value. */
export const MICROSOFT_SIGN_IN = "entra";

function integrationsPath(projectId: string, ...segments: string[]): string {
  const base = `/projects/${encodeURIComponent(projectId)}/integrations`;
  return [base, ...segments.map((segment) => encodeURIComponent(segment))].join("/");
}

function invalidResponse(what: string): AppError {
  return new AppError("UNKNOWN_ERROR", `Received an invalid ${what} from the server.`);
}

function readRecord(payload: unknown, what: string): Record<string, unknown> {
  if (!isObject(payload)) throw invalidResponse(what);
  return payload;
}

function readList(payload: unknown, what: string): unknown[] {
  if (!Array.isArray(payload)) throw invalidResponse(what);
  return payload;
}

function asOptionalNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function asStrings(value: unknown): string[] {
  return asArray(value)
    .map((entry) => asString(entry))
    .filter(Boolean);
}

export function normalizeIntegration(payload: unknown): Integration {
  const record = readRecord(payload, "integration");
  if (!asString(record.id)) throw invalidResponse("integration");
  const counts = isObject(record.toolCounts) ? record.toolCounts : {};
  return {
    id: asString(record.id),
    name: asString(record.name),
    alias: asString(record.alias),
    url: asString(record.url),
    authType: asString(record.authType),
    oauthScopes: asStrings(record.oauthScopes),
    enabled: asBoolean(record.enabled),
    timeoutSeconds: asOptionalNumber(record.timeoutSeconds),
    // An unknown state is never read as connected.
    state: asEnum(record.state, INTEGRATION_STATES, "unverified"),
    problem: asString(record.problem),
    protocolVersion: asString(record.protocolVersion),
    lastError: asString(record.lastError),
    lastErrorAt: asString(record.lastErrorAt),
    lastTestedAt: asString(record.lastTestedAt),
    lastSyncedAt: asString(record.lastSyncedAt),
    credentialState: isObject(record.credential) ? asString(record.credential.state) : "",
    toolCounts: Object.fromEntries(
      CATALOG_TOOL_STATUSES.map((status) => [status, asNumber(counts[status])]),
    ),
    version: asNumber(record.version),
  };
}

function normalizeDefinition(payload: unknown): ToolDefinitionVersion | null {
  if (!isObject(payload) || !asString(payload.id)) return null;
  const annotations = isObject(payload.annotations) ? payload.annotations : {};
  return {
    id: asString(payload.id),
    version: asNumber(payload.version),
    description: asString(payload.description),
    inputSchema: isObject(payload.inputSchema) ? payload.inputSchema : {},
    outputSchema: isObject(payload.outputSchema) ? payload.outputSchema : null,
    annotations: Object.fromEntries(
      Object.entries(annotations).map(([claim, value]) => [claim, asBoolean(value)]),
    ),
    reviewState: asString(payload.reviewState),
  };
}

function normalizePolicy(payload: unknown): ToolPolicy | null {
  if (!isObject(payload)) return null;
  return {
    effect: asString(payload.effect),
    requiresApproval: asBoolean(payload.requiresApproval, true),
    isIdempotent: asBoolean(payload.isIdempotent),
    maxRetries: asNumber(payload.maxRetries),
    retryBaseDelaySeconds: asOptionalNumber(payload.retryBaseDelaySeconds),
    timeoutSeconds: asOptionalNumber(payload.timeoutSeconds),
  };
}

export function normalizeCatalogTool(payload: unknown): CatalogTool {
  const record = readRecord(payload, "integration tool");
  if (!asString(record.id)) throw invalidResponse("integration tool");
  return {
    id: asString(record.id),
    remoteName: asString(record.remoteName),
    status: asEnum(record.status, CATALOG_TOOL_STATUSES, "unavailable"),
    rejectionReason: asString(record.rejectionReason),
    unavailableReason: asString(record.unavailableReason),
    toolId: asString(record.toolId),
    toolName: asString(record.toolName),
    assignedAgents: asNumber(record.assignedAgents),
    policy: normalizePolicy(record.policy),
    current: normalizeDefinition(record.current),
    approved: normalizeDefinition(record.approved),
    changedFields: asStrings(record.changedFields),
  };
}

function normalizeAuthField(payload: unknown): AuthFieldDescriptor {
  const record = readRecord(payload, "authentication field");
  return {
    name: asString(record.name),
    label: asString(record.label),
    input: asEnum(record.input, ["secret", "text", "headers", "oauth"], "secret"),
    maxLength: asNumber(record.maxLength),
    maxItems: asOptionalNumber(record.maxItems),
  };
}

function normalizeAuthType(payload: unknown): AuthTypeDescriptor {
  const record = readRecord(payload, "authentication type");
  return {
    type: asString(record.type),
    label: asString(record.label),
    description: asString(record.description),
    fields: asArray(record.fields).map(normalizeAuthField),
  };
}

export function normalizeDescriptor(payload: unknown): IntegrationDescriptor {
  const record = readRecord(payload, "integration description");
  const review = readRecord(record.review, "integration description");
  const authTypes = asArray(record.authTypes).map(normalizeAuthType);
  if (authTypes.length === 0) throw invalidResponse("integration description");
  return {
    authTypes,
    maxAliasLength: asNumber(record.maxAliasLength),
    maxTimeoutSeconds: asNumber(record.maxTimeoutSeconds),
    operationTimeoutSeconds: asNumber(record.operationTimeoutSeconds),
    review: {
      effects: asStrings(review.effects),
      approvalRequiredEffects: asStrings(review.approvalRequiredEffects),
      effectsRefusedForDestructive: asStrings(review.effectsRefusedForDestructive),
      maxRetries: asNumber(review.maxRetries),
      maxRetryDelaySeconds: asNumber(review.maxRetryDelaySeconds),
    },
  };
}

export async function fetchIntegrationDescriptor(
  projectId: string,
): Promise<IntegrationDescriptor> {
  return normalizeDescriptor(await apiRequest(integrationsPath(projectId, "auth-types")));
}

export async function fetchIntegrations(projectId: string): Promise<Integration[]> {
  const payload = await apiRequest(integrationsPath(projectId));
  return readList(payload, "integration list").map(normalizeIntegration);
}

export async function fetchIntegration(
  projectId: string,
  integrationId: string,
): Promise<Integration> {
  return normalizeIntegration(await apiRequest(integrationsPath(projectId, integrationId)));
}

function readSeconds(value: string): number | null {
  return value.trim() ? Number(value) : null;
}

/** Scopes as typed: separated by spaces, commas or new lines. */
export function parseScopes(value: string): string[] {
  return value.split(/[\s,]+/).filter(Boolean);
}

function configurationBody(values: IntegrationFormValues): Record<string, unknown> {
  return {
    name: values.name.trim(),
    url: values.url.trim(),
    authType: values.authType,
    oauthScopes: values.authType === MICROSOFT_SIGN_IN ? parseScopes(values.oauthScopes) : null,
    enabled: values.enabled,
    timeoutSeconds: readSeconds(values.timeoutSeconds),
  };
}

export async function createIntegration(
  projectId: string,
  values: IntegrationFormValues,
): Promise<Integration> {
  const payload = await apiRequest(integrationsPath(projectId), {
    method: "POST",
    body: { ...configurationBody(values), alias: values.alias.trim() || null },
  });
  return normalizeIntegration(payload);
}

export async function updateIntegration(
  projectId: string,
  existing: Integration,
  values: IntegrationFormValues,
): Promise<Integration> {
  const payload = await apiRequest(integrationsPath(projectId, existing.id), {
    method: "PATCH",
    body: configurationBody(values),
    headers: { "If-Match": `"${existing.version}"` },
  });
  return normalizeIntegration(payload);
}

export async function deleteIntegration(projectId: string, integrationId: string): Promise<void> {
  await apiRequest(integrationsPath(projectId, integrationId), { method: "DELETE" });
}

/** Connects the signed-in user's own account. Nobody else's credential is read or changed. */
export async function saveMyCredential(
  projectId: string,
  integrationId: string,
  credential: CredentialValues,
): Promise<void> {
  await apiRequest(integrationsPath(projectId, integrationId, "my-credential"), {
    method: "PUT",
    body: credential,
  });
}

/**
 * Starts connecting the signed-in user's own Microsoft account: returns the Microsoft address to send the browser to.
 * Nothing is stored until the person signs in and Microsoft sends them back.
 */
export async function startMicrosoftSignIn(
  projectId: string,
  integrationId: string,
): Promise<string> {
  const payload = await apiRequest(
    integrationsPath(projectId, integrationId, "my-credential", "microsoft-sign-in"),
    { method: "POST" },
  );
  const url = asString(readRecord(payload, "sign-in").authorizationUrl);
  if (!url.startsWith("https://")) throw invalidResponse("sign-in");
  return url;
}

export async function removeMyCredential(projectId: string, integrationId: string): Promise<void> {
  await apiRequest(integrationsPath(projectId, integrationId, "my-credential"), {
    method: "DELETE",
  });
}

export async function disconnectIntegration(
  projectId: string,
  integrationId: string,
): Promise<Integration> {
  const payload = await apiRequest(integrationsPath(projectId, integrationId, "disconnect"), {
    method: "POST",
  });
  return normalizeIntegration(payload);
}

/** Testing and synchronising wait for another server, for as long as the backend allows it. */
export async function testIntegration(
  projectId: string,
  integrationId: string,
  timeoutMs: number,
): Promise<ConnectionTestResult> {
  const record = readRecord(
    await apiRequest(integrationsPath(projectId, integrationId, "test"), {
      method: "POST",
      timeoutMs,
    }),
    "connection test",
  );
  return {
    ok: asBoolean(record.ok),
    errorCode: asString(record.errorCode),
    toolCount: asNumber(record.toolCount),
    rejectedCount: asNumber(record.rejectedCount),
  };
}

export async function synchroniseIntegration(
  projectId: string,
  integrationId: string,
  timeoutMs: number,
): Promise<SyncResult> {
  const record = readRecord(
    await apiRequest(integrationsPath(projectId, integrationId, "sync"), {
      method: "POST",
      timeoutMs,
    }),
    "synchronisation result",
  );
  return {
    added: asNumber(record.added),
    changed: asNumber(record.changed),
    returned: asNumber(record.returned),
    missing: asNumber(record.missing),
    invalid: asNumber(record.invalid),
    unchanged: asNumber(record.unchanged),
  };
}

export async function fetchCatalogTools(
  projectId: string,
  integrationId: string,
): Promise<CatalogTool[]> {
  const payload = await apiRequest(integrationsPath(projectId, integrationId, "tools"));
  return readList(payload, "integration tool list").map(normalizeCatalogTool);
}

async function toolAction(
  projectId: string,
  integrationId: string,
  catalogToolId: string,
  action: "approve" | "reject" | "activate" | "deactivate",
  body?: Record<string, unknown>,
): Promise<CatalogTool> {
  const path = integrationsPath(projectId, integrationId, "tools", catalogToolId, action);
  return normalizeCatalogTool(await apiRequest(path, { method: "POST", body }));
}

export function approveCatalogTool(
  projectId: string,
  integrationId: string,
  catalogToolId: string,
  definitionId: string,
  values: ReviewFormValues,
): Promise<CatalogTool> {
  const retries = values.isIdempotent ? Number(values.maxRetries || 0) : 0;
  return toolAction(projectId, integrationId, catalogToolId, "approve", {
    definitionId,
    effect: values.effect,
    requiresApproval: values.requiresApproval,
    isIdempotent: values.isIdempotent,
    maxRetries: retries,
    retryBaseDelaySeconds: retries > 0 ? readSeconds(values.retryBaseDelaySeconds) : null,
    timeoutSeconds: readSeconds(values.timeoutSeconds),
  });
}

export function rejectCatalogTool(
  projectId: string,
  integrationId: string,
  catalogToolId: string,
  definitionId: string,
): Promise<CatalogTool> {
  return toolAction(projectId, integrationId, catalogToolId, "reject", { definitionId });
}

export function setCatalogToolActive(
  projectId: string,
  integrationId: string,
  catalogToolId: string,
  isActive: boolean,
): Promise<CatalogTool> {
  return toolAction(projectId, integrationId, catalogToolId, isActive ? "activate" : "deactivate");
}
