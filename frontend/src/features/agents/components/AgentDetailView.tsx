import type { ReactNode } from "react";
import { useNavigate } from "react-router";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { StatusMessage } from "../../../components/StatusMessage";
import { Tabs, type TabDefinition } from "../../../components/Tabs";
import { TextLink } from "../../../components/TextLink";
import { PageHeader, type BreadcrumbItem } from "../../../layouts/AppShell/PageHeader";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { buildAgentEditorPath } from "../agentRoutes";
import { useAgentDetail, type AgentDetailTabId } from "../hooks/useAgentDetail";
import { AgentOverviewPanel, AgentSkillPanel } from "./AgentDetailPanels";
import { AgentStatusBadge } from "./AgentStatusBadge";
import styles from "./AgentDetailView.module.scss";

interface AgentDetailViewProps {
  agentId: string;
  /** Trail up to and including "Agents" (as a link back to the list). */
  parentBreadcrumbTrail: readonly BreadcrumbItem[];
}

export function AgentDetailView({ agentId, parentBreadcrumbTrail }: AgentDetailViewProps) {
  const navigate = useNavigate();
  const {
    detail,
    isLoading,
    errorMessage,
    isNotFound,
    reload,
    llmConfiguration,
    agentTools,
    activeTabId,
    changeTab,
    isChangingStatus,
    togglePaused,
    isDeleteConfirmOpen,
    openDeleteConfirm,
    closeDeleteConfirm,
    isDeleting,
    confirmDelete,
  } = useAgentDetail(agentId);

  if (!detail) {
    return (
      <>
        <PageHeader breadcrumbTrail={parentBreadcrumbTrail} title="Agent" />
        <div className={styles.statusCard}>
          {isLoading ? (
            <StatusMessage tone="loading" message="Loading agent…" />
          ) : isNotFound ? (
            <p className={styles.notFound}>
              This agent doesn’t exist or was deleted.{" "}
              <TextLink to={ROUTE_PATHS.agents}>Back to agents</TextLink>
            </p>
          ) : (
            <StatusMessage
              tone="error"
              message={errorMessage ?? "We couldn't load this agent."}
              retryLabel="Try again"
              onRetry={reload}
            />
          )}
        </div>
      </>
    );
  }

  const tabs: TabDefinition<AgentDetailTabId>[] = [
    { id: "overview", label: "Overview" },
    { id: "skill", label: "Skill" },
  ];

  const panelsByTab: Record<AgentDetailTabId, ReactNode> = {
    overview: (
      <AgentOverviewPanel agent={detail} llmConfiguration={llmConfiguration} tools={agentTools} />
    ),
    skill: <AgentSkillPanel agent={detail} />,
  };

  return (
    <>
      <PageHeader
        breadcrumbTrail={[...parentBreadcrumbTrail, detail.name]}
        title={detail.name}
        titleAdornment={<AgentStatusBadge status={detail.status} />}
        description={detail.description}
        actions={
          <>
            <Button leadingIcon="pencil" onClick={() => navigate(buildAgentEditorPath(detail.id))}>
              Edit
            </Button>
            {detail.status !== "draft" && (
              <Button
                leadingIcon={detail.status === "paused" ? "play" : "pause"}
                onClick={togglePaused}
                isLoading={isChangingStatus}
              >
                {detail.status === "paused" ? "Resume" : "Pause"}
              </Button>
            )}
            <Button variant="danger" leadingIcon="trash-danger" onClick={openDeleteConfirm}>
              Delete
            </Button>
          </>
        }
      />

      <Tabs
        label="Agent details"
        idPrefix="agent-detail"
        tabs={tabs}
        activeTabId={activeTabId}
        onTabChange={changeTab}
      >
        {panelsByTab[activeTabId]}
      </Tabs>

      {isDeleteConfirmOpen && (
        <ConfirmDialog
          title="Delete agent?"
          message={`${detail.name} will be deleted from this project. This can't be undone.`}
          confirmLabel="Delete"
          cancelLabel="Cancel"
          closeLabel="Close"
          isConfirming={isDeleting}
          onConfirm={confirmDelete}
          onCancel={closeDeleteConfirm}
        />
      )}
    </>
  );
}
