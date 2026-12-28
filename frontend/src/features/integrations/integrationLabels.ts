import type { BadgeTone } from "../../components/Badge";
import type { CatalogToolStatus, IntegrationState, SyncResult } from "./types";

export const STATE_BADGES: Record<IntegrationState, { label: string; tone: BadgeTone }> = {
  unverified: { label: "Not verified", tone: "warning" },
  connected: { label: "Connected", tone: "success" },
  error: { label: "Error", tone: "danger" },
  disconnected: { label: "Disconnected", tone: "neutral" },
};

export const TOOL_STATUS_BADGES: Record<CatalogToolStatus, { label: string; tone: BadgeTone }> = {
  pending_review: { label: "Needs review", tone: "warning" },
  changed: { label: "Changed", tone: "warning" },
  active: { label: "Active", tone: "success" },
  inactive: { label: "Inactive", tone: "neutral" },
  rejected: { label: "Rejected", tone: "danger" },
  invalid: { label: "Refused", tone: "danger" },
  unavailable: { label: "Not listed", tone: "neutral" },
};

/** The statuses a person has something to decide about. */
export const STATUSES_TO_REVIEW: readonly CatalogToolStatus[] = ["pending_review", "changed"];

const UNUSABLE_REASONS: Record<string, string> = {
  disconnected: "The integration is disconnected.",
  integration_disabled: "The integration is turned off.",
  not_connected: "The connection isn't verified. Test it.",
  credential_unavailable: "Connect your account to this integration to use its tools.",
  tool_unavailable: "The server doesn't list this tool any more.",
  tool_invalid: "The tool's definition is refused.",
  definition_not_approved: "The tool hasn't been approved.",
  definition_changed: "The definition changed and needs a new review.",
  tool_inactive: "The tool isn't activated.",
};

/** Why a tool of an integration can't run; "" when it can. */
export function describeUnusable(reason: string): string {
  if (!reason) return "";
  return UNUSABLE_REASONS[reason] ?? `The tool can't be used (${reason}).`;
}

const FAILURES: Record<string, string> = {
  "mcp.authorization_required": "Connect your account first.",
  "mcp.auth_failed": "The server refused the credential.",
  "mcp.egress_denied": "The server's address is not allowed.",
  "mcp.invalid_connection": "The connection settings are not valid.",
  "mcp.unreachable": "The server couldn't be reached.",
  "mcp.timeout": "The server didn't answer in time.",
  "mcp.connection_lost": "The connection to the server was lost.",
  "mcp.server_error": "The server answered with an error.",
  "mcp.protocol_error": "The server didn't answer as an MCP server.",
  "mcp.redirect_refused": "The server redirected the request, which isn't followed.",
  "mcp.response_too_large": "The server's answer is too large.",
  "mcp.unsupported_response": "The server's answer uses an unsupported format.",
  "mcp.discovery_limit": "The server lists more tools than the platform accepts.",
  "mcp.duplicate_tool_name": "The server lists the same tool name more than once.",
  "mcp.tool_name_collision": "Two of the server's tool names are too alike to be told apart.",
  "mcp.definition_changed": "A tool changed on the server. Synchronise and review it.",
  "mcp.tool_unavailable": "A tool is no longer offered by the server. Synchronise.",
};

export function describeFailure(code: string): string {
  if (!code) return "";
  return FAILURES[code] ?? `The server couldn't be used (${code}).`;
}

const CREDENTIAL_STATES: Record<string, string> = {
  "": "Not connected",
  active: "Connected",
  expired: "Expired: connect again",
  revoked: "Not connected",
  reauth_required: "Refused by the server: connect again",
};

export function describeCredential(state: string): string {
  return CREDENTIAL_STATES[state] ?? state;
}

/** A credential value is stored for the viewer, usable or not: there is something to remove. */
export function hasStoredCredential(state: string): boolean {
  return state !== "" && state !== "revoked";
}

const CHANGED_FIELDS: Record<string, string> = {
  description: "description",
  input_schema: "input schema",
  output_schema: "output schema",
  annotations: "server annotations",
  hidden_characters: "invisible characters only",
};

export function describeChangedFields(fields: readonly string[]): string {
  return fields.map((field) => CHANGED_FIELDS[field] ?? field).join(", ");
}

const ANNOTATIONS: Record<string, [whenTrue: string, whenFalse: string]> = {
  readOnlyHint: ["Only reads", "Can change things"],
  destructiveHint: ["Destructive", "Not destructive"],
  idempotentHint: ["Safe to repeat", "Not safe to repeat"],
  openWorldHint: ["Reaches outside systems", "Stays within its own system"],
};

/** What a server claims about a tool. A claim never relaxes the policy. */
export function describeAnnotation(claim: string, isTrue: boolean): string {
  const wording = ANNOTATIONS[claim];
  if (!wording) return `${claim}: ${isTrue ? "yes" : "no"}`;
  return wording[isTrue ? 0 : 1];
}

/** `write_workspace` → "Write workspace". */
export function describeEffect(effect: string): string {
  const words = effect.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function describeSync(result: SyncResult): string {
  const changes = [
    result.added && `${result.added} new`,
    result.changed && `${result.changed} changed`,
    result.returned && `${result.returned} back`,
    result.missing && `${result.missing} no longer listed`,
    result.invalid && `${result.invalid} refused`,
  ].filter(Boolean);
  return changes.length > 0 ? `Synchronised: ${changes.join(", ")}.` : "Synchronised: no changes.";
}
