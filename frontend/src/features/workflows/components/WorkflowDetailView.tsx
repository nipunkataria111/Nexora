import type { ReactNode } from "react";
import { useLocation } from "react-router";
import { Badge } from "../../../components/Badge";
import { StatusMessage } from "../../../components/StatusMessage";
import { Tabs, type TabDefinition } from "../../../components/Tabs";
import { TextLink } from "../../../components/TextLink";
import { PageHeader, type BreadcrumbItem } from "../../../layouts/AppShell/PageHeader";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { useWorkflowDetail, type WorkflowDetailTabId } from "../hooks/useWorkflowDetail";
import { WORKFLOW_STATUS_DISPLAY } from "../workflowLabels";
import { WorkflowBuilderTab } from "./WorkflowBuilderTab";
import { WorkflowDetailsTab } from "./WorkflowDetailsTab";
import styles from "./WorkflowDetailView.module.scss";

/** Router state set when a workflow was just created, so its builder opens in edit mode. */
export interface WorkflowDetailLocationState {
  startInEditMode?: boolean;
  /** The type picked when it was created. */
  workflowTypeId?: string;
}

interface WorkflowDetailViewProps {
  workflowId: string;
  /** Trail up to and including "Workflows" (as a link back to the list). */
  parentBreadcrumbTrail: readonly BreadcrumbItem[];
}

export function WorkflowDetailView({ workflowId, parentBreadcrumbTrail }: WorkflowDetailViewProps) {
  const { detail, isLoading, errorMessage, isNotFound, reload, activeTabId, changeTab } =
    useWorkflowDetail(workflowId);
  const locationState = useLocation().state as WorkflowDetailLocationState | null;

  if (!detail) {
    return (
      <>
        <PageHeader breadcrumbTrail={parentBreadcrumbTrail} title="Workflow" />
        <div className={styles.statusCard}>
          {isLoading ? (
            <StatusMessage tone="loading" message="Loading workflow…" />
          ) : isNotFound ? (
            <p className={styles.notFound}>
              This workflow doesn’t exist or was deleted.{" "}
              <TextLink to={ROUTE_PATHS.workflows}>Back to workflows</TextLink>
            </p>
          ) : (
            <StatusMessage
              tone="error"
              message={errorMessage ?? "We couldn't load this workflow."}
              retryLabel="Try again"
              onRetry={reload}
            />
          )}
        </div>
      </>
    );
  }

  const statusDisplay = WORKFLOW_STATUS_DISPLAY[detail.status];
  const tabs: TabDefinition<WorkflowDetailTabId>[] = [
    { id: "builder", label: "Builder", count: detail.steps.length },
    { id: "details", label: "Details" },
  ];
  const panelsByTab: Record<WorkflowDetailTabId, ReactNode> = {
    builder: (
      <WorkflowBuilderTab
        workflow={detail}
        startInEditMode={locationState?.startInEditMode === true}
        initialTypeId={locationState?.workflowTypeId ?? ""}
      />
    ),
    details: <WorkflowDetailsTab workflow={detail} />,
  };

  return (
    <>
      <PageHeader
        breadcrumbTrail={[...parentBreadcrumbTrail, detail.name]}
        title={detail.name}
        titleAdornment={
          <>
            {detail.version && <Badge tone="neutral">{detail.version}</Badge>}
            <Badge tone={statusDisplay.tone}>{statusDisplay.label}</Badge>
          </>
        }
        description={detail.description}
      />

      <Tabs
        label="Workflow sections"
        idPrefix="workflow-detail"
        tabs={tabs}
        activeTabId={activeTabId}
        onTabChange={changeTab}
      >
        {panelsByTab[activeTabId]}
      </Tabs>
    </>
  );
}
