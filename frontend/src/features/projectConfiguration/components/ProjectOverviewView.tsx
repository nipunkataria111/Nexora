import { useState, type ReactNode } from "react";
import { useNavigate } from "react-router";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { DefinitionList } from "../../../components/DefinitionList";
import { Icon } from "../../../components/Icon";
import { Panel } from "../../../components/Panel";
import { StatusMessage } from "../../../components/StatusMessage";
import { Tabs, type TabDefinition } from "../../../components/Tabs";
import { TextLink } from "../../../components/TextLink";
import { PageHeader, type BreadcrumbItem } from "../../../layouts/AppShell/PageHeader";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { EMPTY_VALUE, formatDateTime, formatInteger } from "../../../utils/formatters";
import { useProjectOverview } from "../hooks/useProjectOverview";
import { useProjectPhases } from "../hooks/useProjectPhases";
import { describePhases } from "../projectLabels";
import { buildConfigurePath, type ConfigureLocationState } from "../projectRoutes";
import type { PhasePlan, ProjectDetail } from "../types";
import {
  ActivityList,
  ActivityTab,
  AgentsAndWorkflowsTab,
  ConfigurationTab,
  IntegrationsTab,
  KnowledgeTab,
} from "./ProjectOverviewTabs";
import { ProjectHealthBadge, ProjectStatusBadge } from "./ProjectBadges";
import styles from "./ProjectOverviewView.module.scss";

type OverviewTabId =
  "overview" | "configuration" | "knowledge" | "agents-workflows" | "integrations" | "activity";

const EDIT_LOCATION_STATE: ConfigureLocationState = { shouldStartEditing: true };

const dateFormatter = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
});

function formatDate(isoTimestamp: string): string {
  const timestamp = new Date(isoTimestamp);
  return Number.isNaN(timestamp.getTime()) ? "—" : dateFormatter.format(timestamp);
}

interface StatCardProps {
  label: string;
  /** null shows "—" (the backend doesn't provide the count yet). */
  value: number | null;
  caption: string;
  to: string;
}

/** Figma 170:6685: label, big number, caption and a chevron; the whole card is a link. */
function StatCard({ label, value, caption, to }: StatCardProps) {
  const navigate = useNavigate();
  return (
    <button type="button" className={styles.statCard} onClick={() => navigate(to)}>
      <span className={styles.statLabel}>{label}</span>
      <span className={styles.statValue}>
        {value === null ? EMPTY_VALUE : formatInteger(value)}
      </span>
      <span className={styles.statCaption}>
        {caption}
        <Icon name="chevron-right" size="md" />
      </span>
    </button>
  );
}

function OverviewPanels({ project, plan }: { project: ProjectDetail; plan: PhasePlan | null }) {
  // Knowledge, integrations and activity have no backend yet (docs/backend-api-gap-analysis.md §3.4).
  return (
    <div className={styles.overview}>
      <div className={styles.stats}>
        <StatCard
          label="Members"
          value={project.members.length}
          caption="Assigned users"
          to={buildConfigurePath(project.id, "members")}
        />
        <StatCard
          label="Knowledge items"
          value={null}
          caption="Documents total"
          to={buildConfigurePath(project.id, "knowledge")}
        />
        <StatCard
          label="Integrations"
          value={null}
          caption="Connected systems"
          to={buildConfigurePath(project.id, "integrations")}
        />
        <StatCard
          label="Recent activity"
          value={null}
          caption="Logged events"
          to={ROUTE_PATHS.history}
        />
      </div>

      <div className={styles.panels}>
        <Panel title="Project details" className={styles.detailsPanel}>
          <DefinitionList
            columns={2}
            items={[
              { term: "Domain", description: project.domainName || "—" },
              { term: "Project manager", description: project.projectManagerName ?? "Unassigned" },
              { term: "Tenant", description: project.tenantName || "—" },
              { term: "Phases", description: describePhases(plan?.phases ?? []) },
              {
                term: "Health",
                description: <ProjectHealthBadge health={project.health} />,
              },
              { term: "Created", description: formatDate(project.createdAt) },
              { term: "Start date", description: formatDate(project.startDate) },
              { term: "Last activity", description: formatDateTime(project.lastActivityAt) },
            ]}
          />
        </Panel>

        <Panel
          title="Recent activity"
          bodySpacing="flush"
          headerActions={
            <TextLink to={ROUTE_PATHS.history} className={styles.viewAll}>
              View all
            </TextLink>
          }
        >
          <ActivityList project={project} />
        </Panel>
      </div>
    </div>
  );
}

interface ProjectOverviewViewProps {
  projectId: string;
  /** Trail up to and including "Project Configuration". */
  parentBreadcrumbTrail: readonly BreadcrumbItem[];
}

export function ProjectOverviewView({
  projectId,
  parentBreadcrumbTrail,
}: ProjectOverviewViewProps) {
  const navigate = useNavigate();
  const overview = useProjectOverview(projectId);
  const { plan } = useProjectPhases(projectId);
  const [activeTabId, setActiveTabId] = useState<OverviewTabId>("overview");
  const { detail } = overview;

  if (!detail) {
    return (
      <>
        <PageHeader breadcrumbTrail={parentBreadcrumbTrail} title="Project" />
        <div className={styles.statusCard}>
          {overview.isLoading ? (
            <StatusMessage tone="loading" message="Loading project…" />
          ) : overview.isNotFound ? (
            <p className={styles.notFound}>
              This project doesn’t exist or was deleted.{" "}
              <TextLink to={ROUTE_PATHS.projectConfiguration}>Back to projects</TextLink>
            </p>
          ) : (
            <StatusMessage
              tone="error"
              message={overview.errorMessage ?? "We couldn't load this project."}
              retryLabel="Try again"
              onRetry={overview.reload}
            />
          )}
        </div>
      </>
    );
  }

  const tabs: TabDefinition<OverviewTabId>[] = [
    { id: "overview", label: "Overview" },
    { id: "configuration", label: "Configuration" },
    { id: "knowledge", label: "Knowledge", count: detail.knowledgeItems.length },
    {
      id: "agents-workflows",
      label: "Agents & workflows",
      count: detail.availableAgentIds.length + detail.workflows.length,
    },
    { id: "integrations", label: "Integrations", count: detail.integrations.length },
    { id: "activity", label: "Activity", count: detail.activity.length },
  ];
  const panelsByTab: Record<OverviewTabId, ReactNode> = {
    overview: <OverviewPanels project={detail} plan={plan} />,
    configuration: <ConfigurationTab project={detail} phaseCount={plan?.phases.length ?? null} />,
    knowledge: <KnowledgeTab project={detail} />,
    "agents-workflows": <AgentsAndWorkflowsTab project={detail} />,
    integrations: <IntegrationsTab project={detail} />,
    activity: <ActivityTab project={detail} />,
  };

  return (
    <>
      <PageHeader
        breadcrumbTrail={[...parentBreadcrumbTrail, detail.name]}
        title={detail.name}
        titleAdornment={<ProjectStatusBadge status={detail.status} />}
        description={detail.description || "No description provided."}
        actions={
          <>
            <Button
              leadingIcon="pencil"
              onClick={() =>
                navigate(buildConfigurePath(detail.id), { state: EDIT_LOCATION_STATE })
              }
            >
              Edit
            </Button>
            <Button
              leadingIcon="target"
              disabled={overview.isActiveProject || detail.status === "archived"}
              onClick={overview.setAsActiveProject}
            >
              {overview.isActiveProject ? "Active project" : "Set as active project"}
            </Button>
            {detail.status !== "archived" && (
              <Button variant="danger" leadingIcon="archive" onClick={overview.openArchiveConfirm}>
                Archive
              </Button>
            )}
          </>
        }
      />

      <Tabs
        label="Project sections"
        idPrefix="project-overview"
        tabs={tabs}
        activeTabId={activeTabId}
        onTabChange={setActiveTabId}
      >
        {panelsByTab[activeTabId]}
      </Tabs>

      {overview.isArchiveConfirmOpen && (
        <ConfirmDialog
          title="Archive project?"
          message={`${detail.name} becomes read-only and disappears from active project lists. You can restore it later.`}
          confirmLabel="Archive"
          cancelLabel="Cancel"
          closeLabel="Close"
          isConfirming={overview.isArchiving}
          onConfirm={overview.confirmArchive}
          onCancel={overview.closeArchiveConfirm}
        />
      )}
    </>
  );
}
