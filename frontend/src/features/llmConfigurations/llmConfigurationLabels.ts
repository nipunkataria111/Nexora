import type { BadgeTone } from "../../components/Badge";
import type { ConnectionTestResult, LlmConnectionStatus } from "./types";

export const CONNECTION_STATUS_DISPLAY: Record<
  LlmConnectionStatus,
  { label: string; tone: BadgeTone }
> = {
  connected: { label: "Connected", tone: "success" },
  needs_attention: { label: "Needs attention", tone: "warning" },
  disconnected: { label: "Disconnected", tone: "danger" },
};

export function describeFailedConnectionTest(result: ConnectionTestResult): string {
  const providerDetail = [
    result.providerStatusCode === null ? "" : `HTTP ${result.providerStatusCode}`,
    result.message,
  ]
    .filter(Boolean)
    .join(": ");
  return providerDetail
    ? `Connection test failed (${providerDetail}). Check the endpoint and API key.`
    : "Connection test failed. Check the endpoint and API key.";
}

export function getEndpointHost(endpoint: string): string {
  try {
    return new URL(endpoint).host;
  } catch {
    return endpoint;
  }
}

/**
 * Human-readable name that tells two configurations of the same provider apart,
 * e.g. "Azure OpenAI (nexora-eastus.openai.azure.com)".
 */
export function describeConfiguration(configuration: {
  provider: string;
  endpoint: string;
}): string {
  const endpointHost = getEndpointHost(configuration.endpoint);
  return endpointHost ? `${configuration.provider} (${endpointHost})` : configuration.provider;
}
