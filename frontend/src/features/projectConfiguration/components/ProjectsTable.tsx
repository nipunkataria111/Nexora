import { Link, useNavigate } from "react-router";
import { Button } from "../../../components/Button";
import { DataTable, type DataTableColumn } from "../../../components/DataTable";
import { buildConfigurePath, buildProjectOverviewPath } from "../projectRoutes";
import type { ProjectSummary } from "../types";
import { ProjectStatusBadge } from "./ProjectBadges";
import styles from "./ProjectsTable.module.scss";
import { EMPTY_VALUE } from "../../../utils/formatters";

interface ProjectsTableProps {
  projects: readonly ProjectSummary[];
  isLoading: boolean;
  errorMessage: string | null;
  emptyMessage: string;
  onRetry: () => void;
}

export function ProjectsTable({
  projects,
  isLoading,
  errorMessage,
  emptyMessage,
  onRetry,
}: ProjectsTableProps) {
  const navigate = useNavigate();

  const columns: DataTableColumn<ProjectSummary>[] = [
    {
      id: "name",
      header: "Project name",
      className: styles.nameColumn,
      renderCell: (project) => (
        <div className={styles.nameCell}>
          <Link
            to={buildProjectOverviewPath(project.id)}
            className={styles.projectName}
            title={project.name}
          >
            {project.name}
          </Link>
          <span className={styles.tenant}>{project.tenantName}</span>
        </div>
      ),
    },
    {
      id: "domain",
      header: "Domain",
      className: styles.domainColumn,
      renderCell: (project) => project.domainName || EMPTY_VALUE,
    },
    {
      id: "manager",
      header: "Project manager",
      className: styles.managerColumn,
      renderCell: (project) =>
        project.projectManagerName ?? <span className={styles.muted}>{EMPTY_VALUE}</span>,
    },
    {
      id: "status",
      header: "Status",
      className: styles.statusColumn,
      renderCell: (project) => <ProjectStatusBadge status={project.status} />,
    },
    {
      id: "actions",
      header: "Actions",
      align: "end",
      className: styles.actionsColumn,
      renderCell: (project) => (
        <div className={styles.actions}>
          <Button
            size="sm"
            leadingIcon="sliders"
            aria-label={`Configure ${project.name}`}
            onClick={() => navigate(buildConfigurePath(project.id))}
          >
            Configure
          </Button>
        </div>
      ),
    },
  ];

  return (
    <DataTable
      caption="Projects"
      columns={columns}
      rows={projects}
      getRowKey={(project) => project.id}
      isLoading={isLoading}
      loadingMessage="Loading projects…"
      emptyMessage={emptyMessage}
      errorMessage={errorMessage}
      retryLabel="Try again"
      onRetry={onRetry}
      isEmbedded
    />
  );
}
