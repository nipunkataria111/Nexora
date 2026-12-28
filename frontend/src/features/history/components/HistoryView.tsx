import { Panel } from "../../../components/Panel";
import { PageHeader } from "../../../layouts/AppShell/PageHeader";
import { useAppSelector } from "../../../store/hooks";
import { selectActiveProject } from "../../projects";
import { useHistory } from "../hooks/useHistory";
import { HistorySkeleton } from "./HistorySkeleton";
import styles from "./HistoryView.module.scss";
import { RunJournal } from "./RunJournal";
import { RunsPanel } from "./RunsPanel";
import { WorkflowPicker } from "./WorkflowPicker";

interface HistoryViewProps {
  breadcrumbTrail: readonly string[];
}

/** Project (top bar) → workflow → run → run details (opens in a dialog over the runs list). */
export function HistoryView({ breadcrumbTrail }: HistoryViewProps) {
  const activeProject = useAppSelector(selectActiveProject);
  const {
    hasProject,
    isProjectResolving,
    workflows,
    selectedWorkflow,
    selectWorkflow,
    userNames,
    runs,
    selectedRun,
    selectRun,
    clearRun,
    journal,
  } = useHistory();

  const description = activeProject
    ? `Past runs of ${activeProject.name}. Change the project in the top bar.`
    : "Review past workflow runs and what each step did.";

  function renderContent() {
    if (isProjectResolving) {
      return <HistorySkeleton label="Loading projects" rows={3} />;
    }
    if (!hasProject) {
      return (
        <Panel title="No project selected">
          <p className={styles.hint}>
            Select a project in the top bar to see its history. If there are none, ask an admin for
            access.
          </p>
        </Panel>
      );
    }
    return (
      <div className={styles.layout}>
        <div className={styles.workflowColumn}>
          <WorkflowPicker
            workflows={workflows.items}
            selectedWorkflowId={selectedWorkflow?.id ?? null}
            isLoading={workflows.isLoading}
            errorMessage={workflows.errorMessage}
            onSelect={selectWorkflow}
            onReload={workflows.reload}
          />
        </div>
        <div className={styles.detailColumn}>
          {selectedWorkflow ? (
            <RunsPanel
              workflowName={selectedWorkflow.name}
              runs={runs.items}
              selectedRunId={selectedRun?.id ?? null}
              userNames={userNames}
              isLoading={runs.isLoading}
              errorMessage={runs.errorMessage}
              resumingRunIds={runs.resumingRunIds}
              resumeFailureMessage={runs.resumeFailureMessage}
              onSelectRun={selectRun}
              onResumeRun={runs.resume}
              onReload={runs.reload}
              hasOlderRuns={runs.hasMore}
              isLoadingOlderRuns={runs.isLoadingOlder}
              olderRunsErrorMessage={runs.olderErrorMessage}
              onLoadOlderRuns={runs.loadOlder}
            />
          ) : (
            <Panel title="Runs">
              <p className={styles.hint}>Select a workflow to see its runs.</p>
            </Panel>
          )}
          {activeProject && selectedWorkflow && selectedRun && (
            <RunJournal
              key={selectedRun.id}
              projectId={activeProject.id}
              run={selectedRun}
              userNames={userNames}
              model={journal.model}
              isLoading={journal.isLoading}
              errorMessage={journal.errorMessage}
              onReload={journal.reload}
              onClose={clearRun}
            />
          )}
        </div>
      </div>
    );
  }

  return (
    <>
      <PageHeader breadcrumbTrail={breadcrumbTrail} title="History" description={description} />
      {renderContent()}
    </>
  );
}
