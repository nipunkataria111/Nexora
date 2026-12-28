import type { BadgeTone } from "../../components/Badge";
import type { SelectOption } from "../../components/SelectInput";
import { getEndpointHost, type LlmConfigurationSummary } from "../llmConfigurations";
import type { AgentScope, AgentStatus } from "./types";

export const AGENT_STATUS_DISPLAY: Record<AgentStatus, { label: string; tone: BadgeTone }> = {
  active: { label: "Active", tone: "success" },
  draft: { label: "Draft", tone: "warning" },
  paused: { label: "Paused", tone: "warning" },
};

export const AGENT_SCOPE_LABELS: Record<AgentScope, string> = {
  global: "Global",
  project: "Project",
};

export const ALL_FILTER_VALUE = "all";

export const STATUS_FILTER_OPTIONS: readonly SelectOption<string>[] = [
  { value: ALL_FILTER_VALUE, label: "All" },
  { value: "active", label: "Active" },
  { value: "draft", label: "Draft" },
  { value: "paused", label: "Paused" },
];

export type AgentListView = "table" | "cards";

export const LIST_VIEW_OPTIONS: readonly SelectOption<AgentListView>[] = [
  { value: "table", label: "Table" },
  { value: "cards", label: "Cards" },
];

/** "Azure OpenAI · nexora-eastus.openai.azure.com" */
export function describeLlmConnection(configuration: LlmConfigurationSummary): string {
  return [configuration.provider, getEndpointHost(configuration.endpoint)]
    .filter(Boolean)
    .join(" · ");
}
