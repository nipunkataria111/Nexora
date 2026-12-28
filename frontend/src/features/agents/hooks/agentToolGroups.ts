/** How the project's tools are offered to an agent: by where they come from. */
import { describeUnusable } from "../../integrations";
import type { ToolSummary } from "../../tools";

export const REST_GROUP_LABEL = "REST tools";

export interface AgentToolOption {
  tool: ToolSummary;
  isSelected: boolean;
  /** A tool nobody could run can't be newly selected; one already mapped stays and can be removed. */
  isSelectable: boolean;
  /** What the tool calls, or why the viewer can't use it. */
  note: string;
}

export interface AgentToolGroup {
  id: string;
  label: string;
  options: AgentToolOption[];
}

function describeTool(tool: ToolSummary): string {
  if (tool.integration) {
    return describeUnusable(tool.integration.unavailableReason) || tool.description;
  }
  return tool.enabled ? tool.target : "Disabled tool";
}

function matches(tool: ToolSummary, groupLabel: string, query: string): boolean {
  return [tool.name, tool.description, groupLabel].some((text) =>
    text.toLowerCase().includes(query),
  );
}

/** REST tools first, then one group per integration; `search` keeps matching tools only. */
export function groupAgentTools(
  tools: readonly ToolSummary[],
  selectedIds: readonly string[],
  search: string,
): AgentToolGroup[] {
  const query = search.trim().toLowerCase();
  const groups = new Map<string, AgentToolGroup>();
  const ordered = [...tools].sort(
    (first, second) =>
      Number(first.integration !== null) - Number(second.integration !== null) ||
      (first.integration?.name ?? "").localeCompare(second.integration?.name ?? ""),
  );
  ordered.forEach((tool) => {
    const id = tool.integration?.id ?? "";
    const label = tool.integration?.name ?? REST_GROUP_LABEL;
    if (query && !matches(tool, label, query)) return;
    const group = groups.get(id) ?? { id: id || "rest", label, options: [] };
    const isSelected = selectedIds.includes(tool.id);
    group.options.push({
      tool,
      isSelected,
      isSelectable: isSelected || tool.integration?.isAssignable !== false,
      note: describeTool(tool),
    });
    groups.set(id, group);
  });
  return [...groups.values()];
}
