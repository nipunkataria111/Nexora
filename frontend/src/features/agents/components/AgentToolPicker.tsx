import { useState } from "react";
import { Badge } from "../../../components/Badge";
import { Checkbox } from "../../../components/Checkbox";
import { SearchInput } from "../../../components/SearchInput";
import { describeEffect } from "../../integrations";
import type { ToolSummary } from "../../tools";
import { groupAgentTools } from "../hooks/agentToolGroups";
import styles from "./AgentToolPicker.module.scss";

interface AgentToolPickerProps {
  tools: readonly ToolSummary[];
  selectedIds: readonly string[];
  hasLoadFailed: boolean;
  onToggle: (toolId: string, isSelected: boolean) => void;
}

export function AgentToolPicker({
  tools,
  selectedIds,
  hasLoadFailed,
  onToggle,
}: AgentToolPickerProps) {
  const [search, setSearch] = useState("");
  const groups = groupAgentTools(tools, selectedIds, search);

  function renderBody() {
    if (hasLoadFailed) return <p>Couldn’t load project tools. Refresh to try again.</p>;
    if (tools.length === 0) return <p>No project tools available.</p>;
    return (
      <>
        <SearchInput
          label="Search tools"
          placeholder="Search tools"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        {groups.length === 0 && <p>No tools match the search.</p>}
        {groups.map((group) => (
          <fieldset key={group.id} className={styles.group}>
            <legend className={styles.legend}>{group.label}</legend>
            {group.options.map(({ tool, isSelected, isSelectable, note }) => (
              <div key={tool.id} className={styles.option}>
                <Checkbox
                  label={tool.name || tool.id}
                  description={note}
                  checked={isSelected}
                  disabled={!isSelectable}
                  onCheckedChange={(isChecked) => onToggle(tool.id, isChecked)}
                />
                <span className={styles.badges}>
                  {tool.effect && <Badge tone="info">{describeEffect(tool.effect)}</Badge>}
                  {tool.requiresApproval && <Badge tone="warning">Needs approval</Badge>}
                  {tool.integration?.isAvailable === false && (
                    <Badge tone="neutral">Unavailable</Badge>
                  )}
                </span>
              </div>
            ))}
          </fieldset>
        ))}
      </>
    );
  }

  return (
    <details className={styles.picker}>
      <summary className={styles.summary}>Mapped tools ({selectedIds.length} selected)</summary>
      <div className={styles.options}>{renderBody()}</div>
    </details>
  );
}
