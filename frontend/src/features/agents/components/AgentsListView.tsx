import { useNavigate } from "react-router";
import { Button } from "../../../components/Button";
import { Icon } from "../../../components/Icon";
import { SearchInput } from "../../../components/SearchInput";
import { SegmentedControl } from "../../../components/SegmentedControl";
import { SelectInput } from "../../../components/SelectInput";
import { TextLink } from "../../../components/TextLink";
import { PageHeader } from "../../../layouts/AppShell/PageHeader";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { LIST_VIEW_OPTIONS, STATUS_FILTER_OPTIONS } from "../agentLabels";
import { buildAgentEditorPath } from "../agentRoutes";
import { useAgentsList } from "../hooks/useAgentsList";
import { AgentCards } from "./AgentCards";
import { AgentsTable } from "./AgentsTable";
import styles from "./AgentsListView.module.scss";

interface AgentsListViewProps {
  breadcrumbTrail: readonly string[];
}

export function AgentsListView({ breadcrumbTrail }: AgentsListViewProps) {
  const navigate = useNavigate();
  const {
    totalCount,
    visibleAgents,
    isLoading,
    errorMessage,
    reloadList,
    searchText,
    setSearchText,
    statusFilter,
    setStatusFilter,
    listView,
    setListView,
  } = useAgentsList();

  const emptyMessage =
    totalCount === 0
      ? "No agents yet. Create one to get started."
      : "No agents match your search or filters.";
  const listProps = {
    agents: visibleAgents,
    isLoading,
    errorMessage,
    emptyMessage,
    onRetry: reloadList,
  };

  return (
    <>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title="Agents"
        description="Define the AI agents of the active project, each with a model and a skill."
        actions={
          <Button
            variant="primary"
            leadingIcon="plus"
            onClick={() => navigate(buildAgentEditorPath(null))}
          >
            Create agent
          </Button>
        }
      />

      <div className={styles.toolbar}>
        <SearchInput
          label="Search agents"
          placeholder="Search agents"
          value={searchText}
          className={styles.search}
          onChange={(event) => setSearchText(event.target.value)}
        />
        <div className={styles.statusFilter}>
          <SelectInput
            aria-label="Filter by status"
            options={STATUS_FILTER_OPTIONS}
            value={statusFilter}
            onValueChange={setStatusFilter}
          />
        </div>
        <div className={styles.viewToggle}>
          <SegmentedControl
            label="View"
            options={LIST_VIEW_OPTIONS}
            value={listView}
            onValueChange={setListView}
          />
        </div>
      </div>

      <div className={styles.results}>
        {listView === "table" ? <AgentsTable {...listProps} /> : <AgentCards {...listProps} />}
      </div>

      {!isLoading && !errorMessage && (
        <p className={styles.footer}>
          <Icon name="layout-grid" size="sm" className={styles.footerIcon} />
          <span aria-live="polite">{`${visibleAgents.length} of ${totalCount} agents.`}</span>
          <TextLink to={ROUTE_PATHS.skillLibrary}>Manage skills</TextLink>
        </p>
      )}
    </>
  );
}
