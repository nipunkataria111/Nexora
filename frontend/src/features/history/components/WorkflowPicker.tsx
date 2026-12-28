import { useState } from "react";
import { Badge } from "../../../components/Badge";
import { Panel } from "../../../components/Panel";
import { SearchInput } from "../../../components/SearchInput";
import { StatusMessage } from "../../../components/StatusMessage";
import { joinClassNames } from "../../../utils/joinClassNames";
import type { WorkflowSummary } from "../../workflows";
import { WORKFLOW_STATUS_BADGES } from "../historyLabels";
import { HistorySkeleton } from "./HistorySkeleton";
import styles from "./WorkflowPicker.module.scss";

interface WorkflowPickerProps {
  workflows: readonly WorkflowSummary[];
  selectedWorkflowId: string | null;
  isLoading: boolean;
  errorMessage: string | null;
  onSelect: (workflowId: string) => void;
  onReload: () => void;
}

/** The active project's workflows as a searchable list; choosing one loads its runs. */
export function WorkflowPicker({
  workflows,
  selectedWorkflowId,
  isLoading,
  errorMessage,
  onSelect,
  onReload,
}: WorkflowPickerProps) {
  const [searchText, setSearchText] = useState("");
  const normalizedQuery = searchText.trim().toLowerCase();
  const visibleWorkflows = normalizedQuery
    ? workflows.filter(
        (workflow) =>
          workflow.name.toLowerCase().includes(normalizedQuery) ||
          workflow.description.toLowerCase().includes(normalizedQuery),
      )
    : workflows;

  function renderBody() {
    if (isLoading) return <HistorySkeleton label="Loading workflows" rows={4} />;
    if (errorMessage) {
      return (
        <div className={styles.state}>
          <StatusMessage
            tone="error"
            message={errorMessage}
            retryLabel="Try again"
            onRetry={onReload}
          />
        </div>
      );
    }
    if (workflows.length === 0) {
      return <p className={styles.state}>This project has no workflows yet.</p>;
    }
    return (
      <>
        <div className={styles.search}>
          <SearchInput
            label="Search workflows"
            placeholder="Search workflows"
            value={searchText}
            onChange={(event) => setSearchText(event.target.value)}
          />
        </div>
        {visibleWorkflows.length === 0 ? (
          <p className={styles.state}>No workflows match your search.</p>
        ) : (
          <ul className={styles.list} aria-label="Workflows">
            {visibleWorkflows.map((workflow) => {
              const statusBadge = WORKFLOW_STATUS_BADGES[workflow.status];
              const isSelected = workflow.id === selectedWorkflowId;
              return (
                <li key={workflow.id}>
                  <button
                    type="button"
                    className={joinClassNames(styles.item, isSelected && styles.selected)}
                    aria-pressed={isSelected}
                    onClick={() => onSelect(workflow.id)}
                  >
                    <span className={styles.itemHeading}>
                      <span className={styles.name}>{workflow.name}</span>
                      <Badge tone={statusBadge.tone}>{statusBadge.label}</Badge>
                    </span>
                    {workflow.description && (
                      <span className={styles.description}>{workflow.description}</span>
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </>
    );
  }

  return (
    <Panel title="Workflows" subtitle="Choose one to see its runs" bodySpacing="flush">
      {renderBody()}
    </Panel>
  );
}
