import { useNavigate } from "react-router";
import { Button } from "../../../components/Button";
import { Icon } from "../../../components/Icon";
import { Panel } from "../../../components/Panel";
import { formatDateTime, formatInteger } from "../../../utils/formatters";
import { AgentStatusBadge, buildAgentDetailPath } from "../../agents";
import { buildWorkflowDetailPath } from "../../workflows";
import { useProjectAgents } from "../hooks/useProjectAgents";
import {
  buildConfigurePath,
  CONFIGURE_PAGE_SECTIONS,
  type ConfigureSectionId,
} from "../projectRoutes";
import type { ProjectDetail } from "../types";
import { AssociationList } from "./AssociationList";
import { toIntegrationItem, toKnowledgeItem } from "./associationItems";
import styles from "./ProjectOverviewTabs.module.scss";

// TODO(design): only the Overview tab has a Figma frame; these tabs reuse the Configure page's
// list patterns and link to the matching Configure section for changes.

interface ProjectTabProps {
  project: ProjectDetail;
}

/** Opens the Configure page (one section of it, when given): an action button like the project list's. */
function ConfigureButton({
  project,
  sectionId,
  children,
}: ProjectTabProps & { sectionId?: ConfigureSectionId; children: string }) {
  const navigate = useNavigate();
  return (
    <Button
      size="sm"
      leadingIcon="sliders"
      onClick={() => void navigate(buildConfigurePath(project.id, sectionId))}
    >
      {children}
    </Button>
  );
}

function ManageButton({ project, sectionId }: ProjectTabProps & { sectionId: ConfigureSectionId }) {
  return (
    <ConfigureButton project={project} sectionId={sectionId}>
      Manage
    </ConfigureButton>
  );
}

// ---------- Configuration ----------

function summarizeSection(
  project: ProjectDetail,
  sectionId: ConfigureSectionId,
  phaseCount: number | null,
): string {
  const countLabel = (count: number, singular: string, plural: string) =>
    `${formatInteger(count)} ${count === 1 ? singular : plural}`;
  switch (sectionId) {
    case "details":
      return project.description || "No description";
    case "phases":
      return phaseCount === null ? "—" : countLabel(phaseCount, "phase", "phases");
    case "domain":
      return `${project.domainName || "No domain"} · ${project.projectManagerName ?? "No project manager"}`;
    case "members":
      return countLabel(project.members.length, "member", "members");
    case "workflows":
      return countLabel(project.workflows.length, "workflow assigned", "workflows assigned");
    case "agents":
      return countLabel(project.availableAgentIds.length, "agent available", "agents available");
    case "knowledge":
      return countLabel(project.knowledgeItems.length, "knowledge item", "knowledge items");
    case "integrations":
      return countLabel(project.integrations.length, "integration", "integrations");
  }
}

/** `phaseCount` is null until the phases are read. */
export function ConfigurationTab({
  project,
  phaseCount = null,
}: ProjectTabProps & { phaseCount?: number | null }) {
  return (
    <Panel
      title="Configuration"
      subtitle="How this project is set up. Open a section to change it."
      headerActions={<ConfigureButton project={project}>Open configuration</ConfigureButton>}
    >
      <AssociationList
        label="Configuration sections"
        emptyMessage=""
        items={CONFIGURE_PAGE_SECTIONS.map((section) => ({
          id: section.id,
          title: section.label,
          subtitle: summarizeSection(project, section.id, phaseCount),
          openPath: buildConfigurePath(project.id, section.id),
        }))}
      />
    </Panel>
  );
}

// ---------- Knowledge ----------

export function KnowledgeTab({ project }: ProjectTabProps) {
  return (
    <Panel
      title="Knowledge"
      subtitle="Knowledge items AI agents may use as context."
      headerActions={<ManageButton project={project} sectionId="knowledge" />}
    >
      <AssociationList
        label="Knowledge items"
        items={project.knowledgeItems.map(toKnowledgeItem)}
        emptyMessage="No knowledge items associated yet."
      />
    </Panel>
  );
}

// ---------- Agents & workflows ----------

/** The project's available agents and assigned workflows (resolved from the project's own lists). */
export function AgentsAndWorkflowsTab({ project }: ProjectTabProps) {
  const projectResources = useProjectAgents(project.id);
  const availableAgentIds = new Set(project.availableAgentIds);
  const loadingOrEmpty = (emptyMessage: string, loadingMessage: string) =>
    projectResources.errorMessage ?? (projectResources.isLoading ? loadingMessage : emptyMessage);
  const agentItems = projectResources.agents
    .filter((agent) => availableAgentIds.has(agent.id))
    .map((agent) => ({
      id: agent.id,
      title: agent.name,
      titleAdornment: <AgentStatusBadge status={agent.status} />,
      subtitle: agent.description,
      openPath: buildAgentDetailPath(agent.id),
    }));
  // Assigned workflows already carry names (the detail resolves them from the project's list).
  const workflowItems = project.workflows.map((workflow) => ({
    id: workflow.id,
    title: workflow.name,
    subtitle: workflow.description,
    openPath: buildWorkflowDetailPath(workflow.id),
  }));

  return (
    <div className={styles.stack}>
      <Panel
        title="Workflows"
        subtitle="Workflows members can run in this project."
        headerActions={<ManageButton project={project} sectionId="workflows" />}
      >
        <AssociationList
          label="Project workflows"
          items={workflowItems}
          emptyMessage="No workflows assigned yet."
        />
      </Panel>
      <Panel
        title="Agents"
        subtitle="Agents that can be invoked from this project."
        headerActions={<ManageButton project={project} sectionId="agents" />}
      >
        <AssociationList
          label="Available agents"
          items={agentItems}
          emptyMessage={loadingOrEmpty(
            "No agents are available in this project.",
            "Loading agents…",
          )}
        />
      </Panel>
    </div>
  );
}

// ---------- Integrations ----------

export function IntegrationsTab({ project }: ProjectTabProps) {
  return (
    <Panel
      title="Integrations"
      subtitle="External systems connected to this project."
      headerActions={<ManageButton project={project} sectionId="integrations" />}
    >
      <AssociationList
        label="Project integrations"
        items={project.integrations.map(toIntegrationItem)}
        emptyMessage="No integrations connected yet."
      />
    </Panel>
  );
}

// ---------- Activity ----------

/** Recent events; shared by the Overview card and the Activity tab. */
export function ActivityList({ project }: ProjectTabProps) {
  if (project.activity.length === 0) {
    return (
      <div className={styles.emptyActivity}>
        <Icon name="inbox" size="2xl" className={styles.emptyIcon} />
        <p className={styles.emptyTitle}>No activity yet</p>
        <p className={styles.emptyText}>Events appear here once the team starts working.</p>
      </div>
    );
  }
  return (
    <ul className={styles.activityList} aria-label="Project activity">
      {project.activity.map((activityEntry) => (
        <li key={activityEntry.id} className={styles.activityItem}>
          <p className={styles.activityTitle}>{activityEntry.title}</p>
          <p className={styles.activityMeta}>
            {`${activityEntry.actorName} · ${formatDateTime(activityEntry.occurredAt)}`}
          </p>
        </li>
      ))}
    </ul>
  );
}

export function ActivityTab({ project }: ProjectTabProps) {
  return (
    <Panel title="Activity" subtitle="Events logged for this project." bodySpacing="flush">
      <ActivityList project={project} />
    </Panel>
  );
}
