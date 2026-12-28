/** An MCP server connected to a project, as `/projects/{projectId}/integrations` describes it. */
export interface Integration {
  id: string;
  name: string;
  /** Part of every local tool name; never changes. */
  alias: string;
  url: string;
  authType: string;
  /** With a Microsoft sign-in ("entra"): what the sign-in asks for. Empty for every other type. */
  oauthScopes: string[];
  enabled: boolean;
  /** Per request; null uses the platform's request timeout. */
  timeoutSeconds: number | null;
  state: IntegrationState;
  /** Why the viewer can run none of its tools now; "" when nothing stops them. */
  problem: string;
  protocolVersion: string;
  /** A stable code of the last failure; "" when the last operation succeeded. */
  lastError: string;
  lastErrorAt: string;
  lastTestedAt: string;
  lastSyncedAt: string;
  /** State of the viewer's own credential; "" when they never connected an account. */
  credentialState: string;
  toolCounts: Partial<Record<CatalogToolStatus, number>>;
  /** Sent as `If-Match` when the configuration is changed. */
  version: number;
}

export const INTEGRATION_STATES = ["unverified", "connected", "error", "disconnected"] as const;
export type IntegrationState = (typeof INTEGRATION_STATES)[number];

export const CATALOG_TOOL_STATUSES = [
  "pending_review",
  "changed",
  "active",
  "inactive",
  "rejected",
  "invalid",
  "unavailable",
] as const;
export type CatalogToolStatus = (typeof CATALOG_TOOL_STATUSES)[number];

export interface ToolDefinitionVersion {
  id: string;
  version: number;
  description: string;
  inputSchema: Record<string, unknown>;
  outputSchema: Record<string, unknown> | null;
  /** What the server claims about the tool. */
  annotations: Record<string, boolean>;
  reviewState: string;
}

export interface ToolPolicy {
  effect: string;
  requiresApproval: boolean;
  isIdempotent: boolean;
  maxRetries: number;
  retryBaseDelaySeconds: number | null;
  timeoutSeconds: number | null;
}

/** One tool a server has listed, with what was decided about it. */
export interface CatalogTool {
  id: string;
  remoteName: string;
  status: CatalogToolStatus;
  rejectionReason: string;
  unavailableReason: string;
  /** The executable tool, once approved. */
  toolId: string;
  toolName: string;
  assignedAgents: number;
  policy: ToolPolicy | null;
  /** The definition the server lists now. */
  current: ToolDefinitionVersion | null;
  /** The definition the executable tool uses. */
  approved: ToolDefinitionVersion | null;
  changedFields: string[];
}

export interface AuthFieldDescriptor {
  name: string;
  label: string;
  /**
   * "secret": one hidden value. "text": one visible value (a user name). "headers": name and value pairs.
   * "oauth": nothing is typed; the person signs in with the identity provider.
   */
  input: "secret" | "text" | "headers" | "oauth";
  maxLength: number;
  maxItems: number | null;
}

export interface AuthTypeDescriptor {
  type: string;
  label: string;
  description: string;
  fields: AuthFieldDescriptor[];
}

export interface ReviewRules {
  effects: string[];
  approvalRequiredEffects: string[];
  effectsRefusedForDestructive: string[];
  maxRetries: number;
  maxRetryDelaySeconds: number;
}

/** What the connection and review forms offer; read from the backend. */
export interface IntegrationDescriptor {
  authTypes: AuthTypeDescriptor[];
  maxAliasLength: number;
  maxTimeoutSeconds: number;
  /** The longest the backend spends on one test or synchronisation. */
  operationTimeoutSeconds: number;
  review: ReviewRules;
}

export interface IntegrationFormValues {
  name: string;
  url: string;
  alias: string;
  authType: string;
  /** Microsoft sign-in only: scopes separated by spaces, commas or new lines. */
  oauthScopes: string;
  timeoutSeconds: string;
  enabled: boolean;
}

export interface HeaderEntry {
  /** Stable key of the form row. */
  rowId: string;
  name: string;
  value: string;
}

export interface CredentialValues {
  /** With "basic" authentication: the user name, often an e-mail address. */
  username?: string;
  token?: string;
  headers?: Record<string, string>;
}

export interface ReviewFormValues {
  effect: string;
  requiresApproval: boolean;
  isIdempotent: boolean;
  maxRetries: string;
  retryBaseDelaySeconds: string;
  timeoutSeconds: string;
  activate: boolean;
}

export interface ConnectionTestResult {
  ok: boolean;
  errorCode: string;
  toolCount: number;
  rejectedCount: number;
}

export interface SyncResult {
  added: number;
  changed: number;
  returned: number;
  missing: number;
  invalid: number;
  unchanged: number;
}
