import { useId, useMemo } from "react";
import { OptionSelect, type RichOption } from "../../../../components/OptionSelect";
import type { WorkflowSummary } from "../../../workflows";
import { AUTO_SELECTION } from "../../hooks/useWorkflowSelection";
import {
  AUTO_DESCRIPTION,
  AUTO_LABEL,
  WORKFLOW_SELECTOR_LABEL,
  WORKFLOW_SELECTOR_PLACEHOLDER,
} from "../../routing/routingCopy";

interface WorkflowSelectorProps {
  /** The active project's runnable workflows. */
  workflows: readonly WorkflowSummary[];
  /** `AUTO_SELECTION` or a workflow id. */
  value: string;
  disabled?: boolean;
  onChange: (value: string) => void;
}

/** Beside the project in the chat box: Auto, or the workflow the next message runs. */
export function WorkflowSelector({ workflows, value, disabled, onChange }: WorkflowSelectorProps) {
  const id = useId();
  const options = useMemo<RichOption[]>(
    () => [
      { value: AUTO_SELECTION, label: AUTO_LABEL, description: AUTO_DESCRIPTION },
      ...workflows.map((workflow) => ({
        value: workflow.id,
        label: workflow.name,
        description: workflow.description || undefined,
      })),
    ],
    [workflows],
  );

  return (
    <OptionSelect
      id={id}
      variant="chip"
      leadingIcon="nav-workflows"
      aria-label={WORKFLOW_SELECTOR_LABEL}
      options={options}
      value={value}
      placeholder={WORKFLOW_SELECTOR_PLACEHOLDER}
      emptyMessage={WORKFLOW_SELECTOR_PLACEHOLDER}
      disabled={disabled}
      onValueChange={onChange}
    />
  );
}
