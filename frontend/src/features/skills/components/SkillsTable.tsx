import { Link, useNavigate } from "react-router";
import { Badge } from "../../../components/Badge";
import { DataTable, type DataTableColumn } from "../../../components/DataTable";
import { formatDate } from "../../../utils/formatters";
import { buildSkillDetailPath } from "../skillRoutes";
import type { SkillSummary } from "../types";
import { SkillRowActions } from "./SkillRowActions";
import { SkillStatusBadge } from "./SkillStatusBadge";
import styles from "./SkillsTable.module.scss";

export interface SkillListProps {
  skills: readonly SkillSummary[];
  isLoading: boolean;
  errorMessage: string | null;
  emptyMessage: string;
  onRetry: () => void;
  busySkillId: string | null;
  onDuplicate: (skill: SkillSummary) => void;
  onToggleStatus: (skill: SkillSummary) => void;
  onDelete: (skill: SkillSummary) => void;
}

export function SkillsTable({
  skills,
  isLoading,
  errorMessage,
  emptyMessage,
  onRetry,
  busySkillId,
  onDuplicate,
  onToggleStatus,
  onDelete,
}: SkillListProps) {
  const navigate = useNavigate();
  // The whole row opens the skill via a row click handler rather than a CSS-stretched link: a
  // stretched `::after` relies on the <tr> being its containing block, which WebKit does not honour,
  // so the overlay escaped the table and swallowed clicks across the page (e.g. "Add Skill").
  const columns: DataTableColumn<SkillSummary>[] = [
    {
      id: "name",
      header: "Skill name",
      className: styles.nameColumn,
      renderCell: (skill) => (
        <div className={styles.nameCell}>
          <span className={styles.nameLine}>
            <Link to={buildSkillDetailPath(skill.id)} className={styles.skillName}>
              {skill.name}
            </Link>
            {skill.usesCode && <Badge tone="info">Code</Badge>}
          </span>
          <span className={styles.description}>{skill.description}</span>
        </div>
      ),
    },
    {
      id: "status",
      header: "Status",
      className: styles.statusColumn,
      renderCell: (skill) => <SkillStatusBadge status={skill.status} />,
    },
    {
      id: "updated",
      header: "Last updated",
      className: styles.updatedColumn,
      renderCell: (skill) => formatDate(skill.updatedAt),
    },
    {
      id: "actions",
      header: "Actions",
      className: styles.actionsColumn,
      renderCell: (skill) => (
        <SkillRowActions
          skill={skill}
          isBusy={busySkillId === skill.id}
          onDuplicate={onDuplicate}
          onToggleStatus={onToggleStatus}
          onDelete={onDelete}
        />
      ),
    },
  ];

  return (
    <DataTable
      caption="Skills"
      columns={columns}
      rows={skills}
      getRowKey={(skill) => skill.id}
      rowClassName={styles.linkedRow}
      onRowClick={(skill) => navigate(buildSkillDetailPath(skill.id))}
      isLoading={isLoading}
      loadingMessage="Loading skills…"
      emptyMessage={emptyMessage}
      errorMessage={errorMessage}
      retryLabel="Try again"
      onRetry={onRetry}
    />
  );
}
