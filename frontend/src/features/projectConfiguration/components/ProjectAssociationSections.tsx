import { useState } from "react";
import { AgentStatusBadge, buildAgentDetailPath, type AgentSummary } from "../../agents";
import { buildWorkflowDetailPath } from "../../workflows";
import {
  CONFIGURE_SECTIONS,
  EDITABLE_CONFIGURE_SECTIONS,
  type ConfigureSectionId,
} from "../projectRoutes";
import type {
  ProjectIntegration,
  ProjectKnowledgeItem,
  ProjectUpdate,
  ProjectWorkflow,
} from "../types";
import { AssociationList, SelectableList, type AssociationItem } from "./AssociationList";
import { toIntegrationItem, toKnowledgeItem } from "./associationItems";
import { ConfigureSectionPanel, type ConfigureSectionProps } from "./ConfigureSectionPanel";
import { Badge } from "../../../components/Badge";

function sectionCopy(sectionId: ConfigureSectionId) {
  const section = CONFIGURE_SECTIONS.find((candidate) => candidate.id === sectionId);
  return {
    title: section?.label ?? "",
    description: section?.description ?? "",
    isEditable: EDITABLE_CONFIGURE_SECTIONS.has(sectionId),
  };
}

interface SelectionSectionProps extends ConfigureSectionProps {
  sectionId: ConfigureSectionId;
  listLabel: string;
  savedIds: readonly string[];
  /** Read-only rows, as designed. */
  viewItems: readonly AssociationItem[];
  /** Every choosable item for edit mode. */
  choices: readonly AssociationItem[];
  viewEmptyMessage: string;
  choicesEmptyMessage: string;
  buildUpdate: (selectedIds: string[]) => ProjectUpdate;
}

/**
 * Shared shape of the Workflow / Agent / Knowledge / Integration sections: a linked list in view
 * mode and a checkbox list of everything choosable in edit mode.
 * TODO(design): these edit modes have no Figma frames yet.
 */
function SelectionSection({
  sectionId,
  listLabel,
  savedIds,
  viewItems,
  choices,
  viewEmptyMessage,
  choicesEmptyMessage,
  buildUpdate,
  ...sectionProps
}: SelectionSectionProps) {
  const [selectedIds, setSelectedIds] = useState<ReadonlySet<string>>(() => new Set(savedIds));

  function startEditing() {
    setSelectedIds(new Set(savedIds));
    sectionProps.onStartEditing();
  }

  function toggle(itemId: string, isSelected: boolean) {
    setSelectedIds((currentIds) => {
      const nextIds = new Set(currentIds);
      if (isSelected) nextIds.add(itemId);
      else nextIds.delete(itemId);
      return nextIds;
    });
  }

  function submit() {
    // Keep the catalogue order so saves are deterministic.
    const orderedIds = choices
      .map((choice) => choice.id)
      .filter((itemId) => selectedIds.has(itemId));
    void sectionProps.onSave(buildUpdate(orderedIds));
  }

  return (
    <ConfigureSectionPanel
      {...sectionCopy(sectionId)}
      canEdit={sectionProps.canEdit}
      isEditing={sectionProps.isEditing}
      isSaving={sectionProps.isSaving}
      onStartEditing={startEditing}
      onCancel={sectionProps.onCancel}
      onSubmit={submit}
    >
      {sectionProps.isEditing ? (
        <SelectableList
          label={listLabel}
          items={choices}
          selectedIds={selectedIds}
          onToggle={toggle}
          emptyMessage={choicesEmptyMessage}
        />
      ) : (
        <AssociationList label={listLabel} items={viewItems} emptyMessage={viewEmptyMessage} />
      )}
    </ConfigureSectionPanel>
  );
}

// ---------- Workflow assignment ----------

interface WorkflowsSectionProps extends ConfigureSectionProps {
  /** Every workflow in the project (the choices). */
  workflows: readonly ProjectWorkflow[];
}

/** Assigns workflows from the project's own (workflows are created inside a project). */
export function WorkflowsSection({ workflows, ...sectionProps }: WorkflowsSectionProps) {
  const toItem = (workflow: { id: string; name: string; description: string }) => ({
    id: workflow.id,
    title: workflow.name,
    subtitle: workflow.description,
    openPath: buildWorkflowDetailPath(workflow.id),
  });

  return (
    <SelectionSection
      {...sectionProps}
      sectionId="workflows"
      listLabel="Assigned workflows"
      savedIds={sectionProps.project.workflows.map((workflow) => workflow.id)}
      viewItems={sectionProps.project.workflows.map(toItem)}
      choices={workflows.map(({ id, name, description }) => ({
        id,
        title: name,
        subtitle: description,
      }))}
      viewEmptyMessage="No workflows assigned yet."
      choicesEmptyMessage="No active workflows to assign. Activate one under Workflows first."
      buildUpdate={(workflowIds) => ({ section: "workflows", workflowIds })}
    />
  );
}

// ---------- Agent availability ----------

interface AgentsSectionProps extends ConfigureSectionProps {
  agents: readonly AgentSummary[];
}

/** The project's agents and whether each is available (`availableAgents`; read-only for now). */
export function AgentsSection({ agents, ...sectionProps }: AgentsSectionProps) {
  const availableIds = new Set(sectionProps.project.availableAgentIds);
  const agentItems = agents.map((agent) => {
    const isAvailable = availableIds.has(agent.id);
    return {
      id: agent.id,
      title: agent.name,
      titleAdornment: <AgentStatusBadge status={agent.status} />,
      subtitle: agent.description,
      openPath: buildAgentDetailPath(agent.id),
      trailing: (
        <Badge tone={isAvailable ? "success" : "neutral"}>
          {isAvailable ? "Available" : "Off"}
        </Badge>
      ),
    };
  });

  return (
    <SelectionSection
      {...sectionProps}
      sectionId="agents"
      listLabel="Agents"
      savedIds={sectionProps.project.availableAgentIds}
      viewItems={agentItems}
      choices={agentItems}
      viewEmptyMessage="No agents in this project yet. Create one under Agents."
      choicesEmptyMessage="No agents exist yet. Create one under Agents."
      buildUpdate={(agentIds) => ({ section: "agents", agentIds })}
    />
  );
}

// ---------- Knowledge associations ----------

interface KnowledgeSectionProps extends ConfigureSectionProps {
  catalog: readonly ProjectKnowledgeItem[];
}

export function KnowledgeSection({ catalog, ...sectionProps }: KnowledgeSectionProps) {
  return (
    <SelectionSection
      {...sectionProps}
      sectionId="knowledge"
      listLabel="Knowledge items"
      savedIds={sectionProps.project.knowledgeItems.map((knowledgeItem) => knowledgeItem.id)}
      viewItems={sectionProps.project.knowledgeItems.map(toKnowledgeItem)}
      choices={catalog.map(toKnowledgeItem)}
      viewEmptyMessage="No knowledge items associated yet."
      choicesEmptyMessage="No knowledge items available. Add some under Knowledge first."
      buildUpdate={(knowledgeItemIds) => ({ section: "knowledge", knowledgeItemIds })}
    />
  );
}

// ---------- Integration associations ----------

interface IntegrationsSectionProps extends ConfigureSectionProps {
  catalog: readonly ProjectIntegration[];
}

export function IntegrationsSection({ catalog, ...sectionProps }: IntegrationsSectionProps) {
  return (
    <SelectionSection
      {...sectionProps}
      sectionId="integrations"
      listLabel="Integrations"
      savedIds={sectionProps.project.integrations.map((integration) => integration.id)}
      viewItems={sectionProps.project.integrations.map(toIntegrationItem)}
      choices={catalog.map(toIntegrationItem)}
      viewEmptyMessage="No integrations connected yet."
      choicesEmptyMessage="No integrations available. Connect one under Integrations first."
      buildUpdate={(integrationIds) => ({ section: "integrations", integrationIds })}
    />
  );
}
