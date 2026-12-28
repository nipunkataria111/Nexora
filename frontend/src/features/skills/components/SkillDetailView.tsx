import { useNavigate } from "react-router";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { StatusMessage } from "../../../components/StatusMessage";
import { TextLink } from "../../../components/TextLink";
import { PageHeader, type BreadcrumbItem } from "../../../layouts/AppShell/PageHeader";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { useSkillDetail } from "../hooks/useSkillDetail";
import { describeStatusToggle } from "../skillLabels";
import { buildSkillEditorPath } from "../skillRoutes";
import { SkillFilesSection, SkillOverviewPanel } from "./SkillDetailSections";
import { SkillStatusBadge } from "./SkillStatusBadge";
import styles from "./SkillDetailView.module.scss";

interface SkillDetailViewProps {
  skillId: string;
  /** Trail up to and including "Skill Library" (as a link back to the list). */
  parentBreadcrumbTrail: readonly BreadcrumbItem[];
}

export function SkillDetailView({ skillId, parentBreadcrumbTrail }: SkillDetailViewProps) {
  const navigate = useNavigate();
  const skillDetail = useSkillDetail(skillId);
  const { detail } = skillDetail;

  if (!detail) {
    return (
      <>
        <PageHeader breadcrumbTrail={parentBreadcrumbTrail} title="Skill" />
        <div className={styles.statusCard}>
          {skillDetail.isLoading ? (
            <StatusMessage tone="loading" message="Loading skill…" />
          ) : skillDetail.isNotFound ? (
            <p className={styles.notFound}>
              This skill doesn’t exist or was deleted.{" "}
              <TextLink to={ROUTE_PATHS.skillLibrary}>Back to Skill Library</TextLink>
            </p>
          ) : (
            <StatusMessage
              tone="error"
              message={skillDetail.errorMessage ?? "We couldn't load this skill."}
              retryLabel="Try again"
              onRetry={skillDetail.reload}
            />
          )}
        </div>
      </>
    );
  }

  return (
    <>
      <PageHeader
        breadcrumbTrail={[...parentBreadcrumbTrail, detail.name]}
        title={detail.name}
        titleAdornment={<SkillStatusBadge status={detail.status} />}
        description={detail.description}
        actions={
          <>
            <Button leadingIcon="pencil" onClick={() => navigate(buildSkillEditorPath(detail.id))}>
              Edit
            </Button>
            <Button
              leadingIcon="copy"
              disabled={skillDetail.isBusy}
              onClick={skillDetail.duplicate}
            >
              Duplicate
            </Button>
            <Button
              leadingIcon="power"
              disabled={skillDetail.isBusy}
              onClick={skillDetail.toggleStatus}
            >
              {describeStatusToggle(detail.status)}
            </Button>
            <Button
              variant="danger"
              leadingIcon="trash-danger"
              onClick={skillDetail.openDeleteConfirm}
            >
              Delete
            </Button>
          </>
        }
      />

      <div className={styles.sections}>
        <SkillOverviewPanel skill={detail} />
        <SkillFilesSection skill={detail} />
      </div>

      {skillDetail.isDeleteConfirmOpen && (
        <ConfirmDialog
          title="Delete skill?"
          message={`${detail.name} will be deleted from this project's Skill Library. This can't be undone.`}
          confirmLabel="Delete"
          cancelLabel="Cancel"
          closeLabel="Close"
          isConfirming={skillDetail.isBusy}
          onConfirm={skillDetail.confirmDelete}
          onCancel={skillDetail.closeDeleteConfirm}
        />
      )}
    </>
  );
}
