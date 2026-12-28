import { useState, type ReactNode } from "react";
import { useNavigate } from "react-router";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { Icon } from "../../../components/Icon";
import { StatusMessage } from "../../../components/StatusMessage";
import { TextLink } from "../../../components/TextLink";
import { PageHeader, type BreadcrumbItem } from "../../../layouts/AppShell/PageHeader";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { joinClassNames } from "../../../utils/joinClassNames";
import { requireAction, requireAnyOf, useAuthorization } from "../../../authorization";
import { useDeleteProject } from "../hooks/useDeleteProject";
import { useProjectConfigure } from "../hooks/useProjectConfigure";
import {
  buildProjectOverviewPath,
  CONFIGURE_PAGE_SECTIONS,
  type ConfigureSectionId,
} from "../projectRoutes";
import type { ConfigureSectionProps } from "./ConfigureSectionPanel";
import {
  AgentsSection,
  IntegrationsSection,
  KnowledgeSection,
  WorkflowsSection,
} from "./ProjectAssociationSections";
import { PhasesSection } from "./PhasesSection";
import { ProjectStatusBadge } from "./ProjectBadges";
import styles from "./ProjectConfigureView.module.scss";
import { DetailsSection, DomainSection, MembersSection } from "./ProjectProfileSections";

interface ProjectConfigureViewProps {
  projectId: string;
  /** Trail up to and including "Project Configuration". */
  parentBreadcrumbTrail: readonly BreadcrumbItem[];
}

export function ProjectConfigureView({
  projectId,
  parentBreadcrumbTrail,
}: ProjectConfigureViewProps) {
  const navigate = useNavigate();
  const configure = useProjectConfigure(projectId);
  const { can } = useAuthorization();
  const deletion = useDeleteProject(projectId);
  const [isDeleteConfirmOpen, setIsDeleteConfirmOpen] = useState(false);
  const { detail } = configure;

  if (!detail) {
    return (
      <>
        <PageHeader breadcrumbTrail={parentBreadcrumbTrail} title="Project" />
        <div className={styles.statusCard}>
          {configure.isLoading ? (
            <StatusMessage tone="loading" message="Loading project…" />
          ) : configure.isNotFound ? (
            <p className={styles.notFound}>
              This project doesn’t exist or was deleted.{" "}
              <TextLink to={ROUTE_PATHS.projectConfiguration}>Back to projects</TextLink>
            </p>
          ) : (
            <StatusMessage
              tone="error"
              message={configure.errorMessage ?? "We couldn't load this project."}
              retryLabel="Try again"
              onRetry={configure.reload}
            />
          )}
        </div>
      </>
    );
  }

  const editableRequirement =
    configure.activeSection.id === "members"
      ? requireAction("role.assign")
      : configure.activeSection.id === "workflows"
        ? requireAnyOf(requireAction("workflow.create"), requireAction("workflow.update"))
        : requireAction("project.update");
  const sectionProps: ConfigureSectionProps = {
    project: detail,
    isEditing: configure.isEditing && can(editableRequirement),
    isSaving: configure.isSaving,
    onStartEditing: configure.startEditing,
    onCancel: configure.cancelEditing,
    onSave: configure.saveSection,
    canEdit: can(editableRequirement),
  };
  const sectionsById: Record<ConfigureSectionId, ReactNode> = {
    details: <DetailsSection {...sectionProps} />,
    domain: <DomainSection {...sectionProps} domains={configure.formOptions?.domains ?? []} />,
    members: <MembersSection {...sectionProps} />,
    phases: <PhasesSection projectId={detail.id} />,
    workflows: <WorkflowsSection {...sectionProps} workflows={detail.projectWorkflows} />,
    agents: <AgentsSection {...sectionProps} agents={configure.agents} />,
    knowledge: (
      <KnowledgeSection {...sectionProps} catalog={configure.formOptions?.knowledgeItems ?? []} />
    ),
    integrations: (
      <IntegrationsSection {...sectionProps} catalog={configure.formOptions?.integrations ?? []} />
    ),
  };

  return (
    <>
      <PageHeader
        breadcrumbTrail={[...parentBreadcrumbTrail, detail.name]}
        title={detail.name}
        titleAdornment={<ProjectStatusBadge status={detail.status} />}
        description="Configure details, domain, members and phases for this project."
        actions={
          <>
            <Button
              variant="ghost"
              leadingIcon="arrow-left"
              onClick={() => navigate(ROUTE_PATHS.projectConfiguration)}
            >
              Back to list
            </Button>
            <Button
              leadingIcon="external-link"
              onClick={() => navigate(buildProjectOverviewPath(detail.id))}
            >
              Open project
            </Button>
            {can(requireAction("project.delete")) && detail.status !== "archived" && (
              <Button
                variant="danger"
                leadingIcon="trash-danger"
                onClick={() => setIsDeleteConfirmOpen(true)}
              >
                Delete project
              </Button>
            )}
          </>
        }
      />

      <div className={styles.layout}>
        {configure.isCreatedBannerVisible && (
          <div className={styles.banner} role="status">
            <Icon name="check-circle" size="lg" className={styles.bannerIcon} />
            <div>
              <p className={styles.bannerTitle}>Project created</p>
              <p className={styles.bannerText}>
                Now configure its details, domain and members.{" "}
                <button
                  type="button"
                  className={styles.bannerDismiss}
                  onClick={configure.dismissCreatedBanner}
                >
                  Dismiss
                </button>
              </p>
            </div>
          </div>
        )}

        <div className={styles.workspace}>
          <nav className={styles.sectionNav} aria-label="Configuration sections">
            <ul>
              {CONFIGURE_PAGE_SECTIONS.map((section) => {
                const isActive = section.id === configure.activeSection.id;
                return (
                  <li key={section.id}>
                    <button
                      type="button"
                      aria-current={isActive ? "page" : undefined}
                      className={joinClassNames(
                        styles.sectionLink,
                        isActive && styles.sectionLinkActive,
                      )}
                      onClick={() => configure.changeSection(section.id)}
                    >
                      {section.label}
                    </button>
                  </li>
                );
              })}
            </ul>
          </nav>
          <div className={styles.sectionBody}>
            {/* Keyed so switching sections or projects always starts from saved values. */}
            <div key={`${detail.id}-${configure.activeSection.id}`}>
              {sectionsById[configure.activeSection.id]}
            </div>
          </div>
        </div>
      </div>

      {isDeleteConfirmOpen && (
        <ConfirmDialog
          title="Delete project?"
          message={`${detail.name} is removed for everyone. A project with runs in progress can't be deleted.`}
          confirmLabel="Delete project"
          cancelLabel="Cancel"
          closeLabel="Close"
          isConfirming={deletion.isDeleting}
          onConfirm={() => void deletion.deleteProject(detail.name)}
          onCancel={() => setIsDeleteConfirmOpen(false)}
        />
      )}
    </>
  );
}
