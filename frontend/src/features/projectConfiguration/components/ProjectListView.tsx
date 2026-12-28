import { useNavigate } from "react-router";
import { Button } from "../../../components/Button";
import { SearchInput } from "../../../components/SearchInput";
import { SelectInput } from "../../../components/SelectInput";
import { PageHeader } from "../../../layouts/AppShell/PageHeader";
import { useProjectList } from "../hooks/useProjectList";
import { useProjectRowExtras } from "../hooks/useProjectRowExtras";
import { STATUS_FILTER_OPTIONS } from "../projectLabels";
import { ADD_PROJECT_PATH } from "../projectRoutes";
import styles from "./ProjectListView.module.scss";
import { ProjectsTable } from "./ProjectsTable";
import { useAuthorization, requireAction } from "../../../authorization";

interface ProjectListViewProps {
  breadcrumbTrail: readonly string[];
}

export function ProjectListView({ breadcrumbTrail }: ProjectListViewProps) {
  const navigate = useNavigate();
  const projectList = useProjectList();
  const { can } = useAuthorization();
  const visibleProjects = useProjectRowExtras(projectList.visibleProjects);
  const hasResults = !projectList.isLoading && !projectList.errorMessage;
  const emptyMessage =
    projectList.totalCount === 0
      ? "No projects yet. Add one to get started."
      : "No projects match your search or filters.";

  return (
    <>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title="Project Configuration"
        description="Add projects and configure members, workflows, agents, knowledge and integrations."
        actions={
          can(requireAction("project.create")) ? (
            <Button variant="primary" leadingIcon="plus" onClick={() => navigate(ADD_PROJECT_PATH)}>
              Add Project
            </Button>
          ) : null
        }
      />

      <section className={styles.card} aria-label="Projects">
        <div className={styles.toolbar}>
          <SearchInput
            label="Search projects"
            placeholder="Search projects"
            value={projectList.searchText}
            className={styles.search}
            onChange={(event) => projectList.setSearchText(event.target.value)}
          />
          <div className={styles.filter}>
            <SelectInput
              aria-label="Filter by domain"
              options={projectList.domainFilterOptions}
              value={projectList.domainFilter}
              onValueChange={projectList.setDomainFilter}
            />
          </div>
          <div className={styles.filter}>
            <SelectInput
              aria-label="Filter by status"
              options={STATUS_FILTER_OPTIONS}
              value={projectList.statusFilter}
              onValueChange={projectList.setStatusFilter}
            />
          </div>
          {hasResults && (
            <p className={styles.count} aria-live="polite">
              {`${projectList.matchingCount} of ${projectList.totalCount} projects`}
            </p>
          )}
        </div>

        <ProjectsTable
          projects={visibleProjects}
          isLoading={projectList.isLoading}
          errorMessage={projectList.errorMessage}
          emptyMessage={emptyMessage}
          onRetry={projectList.reloadList}
        />

        {hasResults && projectList.matchingCount > 0 && (
          <nav className={styles.pagination} aria-label="Projects pages">
            <p className={styles.range}>
              {`${projectList.firstRowNumber}–${projectList.lastRowNumber} of ${projectList.matchingCount}`}
            </p>
            <div className={styles.pageControls}>
              <Button
                size="sm"
                disabled={projectList.currentPage === 1}
                onClick={() => projectList.goToPage(projectList.currentPage - 1)}
              >
                Previous
              </Button>
              <span className={styles.pageLabel}>
                {`Page ${projectList.currentPage} of ${projectList.pageCount}`}
              </span>
              <Button
                size="sm"
                disabled={projectList.currentPage === projectList.pageCount}
                onClick={() => projectList.goToPage(projectList.currentPage + 1)}
              >
                Next
              </Button>
            </div>
          </nav>
        )}
      </section>
    </>
  );
}
