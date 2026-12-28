import { useId, useRef, type ChangeEvent } from "react";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { Icon } from "../../../components/Icon";
import { StatusMessage } from "../../../components/StatusMessage";
import { TextLink } from "../../../components/TextLink";
import { PageHeader, type BreadcrumbItem } from "../../../layouts/AppShell/PageHeader";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { joinClassNames } from "../../../utils/joinClassNames";
import { useSkillEditor } from "../hooks/useSkillEditor";
import { ALLOWED_SKILL_FILE_EXTENSIONS } from "../hooks/useSkillFileDrafts";
import { buildSkillDetailPath } from "../skillRoutes";
import { SkillStatusBadge } from "./SkillStatusBadge";
import styles from "./SkillEditorView.module.scss";
import { SkillSettingsForm } from "./SkillSettingsForm";
import { SkillWorkspace } from "./SkillWorkspace";

interface SkillEditorViewProps {
  skillId: string;
  /** Trail up to and including "Skill Library" (as a link back to the list). */
  parentBreadcrumbTrail: readonly BreadcrumbItem[];
}

function pluralizeErrors(errorCount: number): string {
  return `${errorCount} error${errorCount === 1 ? "" : "s"}`;
}

/** Skill Editor (Figma 40:12973): settings card above the SKILL.md workspace. */
export function SkillEditorView({ skillId, parentBreadcrumbTrail }: SkillEditorViewProps) {
  const editor = useSkillEditor(skillId);
  const { skill, settings, fileDrafts } = editor;
  const settingsBodyId = useId();
  const uploadInputRef = useRef<HTMLInputElement>(null);

  function handleUpload(event: ChangeEvent<HTMLInputElement>) {
    const [selectedFile] = Array.from(event.target.files ?? []);
    if (selectedFile) fileDrafts.uploadFile(selectedFile);
    event.target.value = "";
  }

  if (!skill || !settings || editor.isLoading) {
    return (
      <>
        <PageHeader breadcrumbTrail={parentBreadcrumbTrail} title="Skill Editor" />
        <div className={styles.statusCard}>
          {editor.isNotFound ? (
            <p className={styles.notFound}>
              This skill doesn’t exist or was deleted.{" "}
              <TextLink to={ROUTE_PATHS.skillLibrary}>Back to Skill Library</TextLink>
            </p>
          ) : editor.loadErrorMessage && !skill ? (
            <StatusMessage tone="error" message={editor.loadErrorMessage} />
          ) : (
            <StatusMessage tone="loading" message="Loading skill…" />
          )}
        </div>
      </>
    );
  }

  const isBusy = editor.savingMode !== null;
  const hasBlockingErrors = editor.errorCount > 0;
  const breadcrumbTrail: BreadcrumbItem[] = [
    ...parentBreadcrumbTrail,
    { label: skill.name, to: buildSkillDetailPath(skill.id) },
    "Edit",
  ];

  return (
    <>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title={settings.name.trim() || skill.name}
        titleAdornment={
          <>
            <SkillStatusBadge status={skill.status} />
            {editor.isDirty && (
              <span className={styles.unsaved} role="status">
                Unsaved changes
              </span>
            )}
          </>
        }
        description={`Skill Editor · ${skill.version || "v0.1"}`}
      />

      <div className={styles.toolbar} role="toolbar" aria-label="Skill editor actions">
        <div className={styles.toolbarGroup}>
          <Button variant="ghost" leadingIcon="arrow-left" onClick={editor.goBack}>
            Back
          </Button>
          <Button
            leadingIcon="save"
            isLoading={editor.savingMode === "draft"}
            disabled={isBusy}
            onClick={editor.saveDraft}
          >
            Save Draft
          </Button>
          <Button leadingIcon="flask" disabled={!editor.canRunTest} onClick={editor.runTest}>
            Test Skill
          </Button>
          <Button leadingIcon="shield-check" onClick={editor.validate}>
            Validate
          </Button>
          {editor.hasValidated && hasBlockingErrors && (
            <span className={styles.errorCount}>
              <Icon name="info" size="sm" />
              {pluralizeErrors(editor.errorCount)}
            </span>
          )}
        </div>
        <div className={styles.toolbarGroup}>
          {hasBlockingErrors && (
            <span className={styles.activateHint}>
              Fix {editor.errorCount} validation error{editor.errorCount === 1 ? "" : "s"} first
            </span>
          )}
          <Button
            variant="primary"
            leadingIcon="rocket"
            isLoading={editor.savingMode === "publish"}
            disabled={hasBlockingErrors || isBusy}
            onClick={editor.publish}
          >
            Publish
          </Button>
        </div>
      </div>

      <section className={styles.settingsCard} aria-label="Skill settings">
        <h2 className={styles.settingsHeading}>
          <button
            type="button"
            className={styles.settingsToggle}
            aria-expanded={editor.isSettingsOpen}
            aria-controls={settingsBodyId}
            onClick={editor.toggleSettings}
          >
            <Icon
              name="chevron-down"
              size="sm"
              className={joinClassNames(
                styles.toggleChevron,
                !editor.isSettingsOpen && styles.toggleChevronCollapsed,
              )}
            />
            Skill settings
          </button>
        </h2>
        <div id={settingsBodyId} className={styles.settingsBody} hidden={!editor.isSettingsOpen}>
          <SkillSettingsForm
            settings={settings}
            status={skill.status}
            errors={editor.visibleErrors}
            onFieldChange={editor.updateField}
          />
        </div>
      </section>

      <SkillWorkspace
        files={fileDrafts.files}
        activeFile={fileDrafts.activeFile}
        onSelectFile={fileDrafts.selectFile}
        onActiveFileChange={fileDrafts.updateActiveFileContent}
        fileActions={
          <>
            <Button
              variant="ghost"
              size="sm"
              leadingIcon="upload"
              onClick={() => uploadInputRef.current?.click()}
            >
              Upload file
            </Button>
            <input
              ref={uploadInputRef}
              type="file"
              accept={ALLOWED_SKILL_FILE_EXTENSIONS.join(",")}
              className={styles.hiddenInput}
              tabIndex={-1}
              aria-hidden="true"
              onChange={handleUpload}
            />
            <p className={styles.fileHint}>
              Uploading a {ALLOWED_SKILL_FILE_EXTENSIONS.join(" ")} file replaces SKILL.md.
            </p>
          </>
        }
        testState={editor.testState}
        canRunTest={editor.canRunTest}
        onRunTest={editor.runTest}
        isTestPanelOpen={editor.isTestPanelOpen}
        onTestPanelToggle={editor.toggleTestPanel}
      />

      {editor.isLeaveConfirmOpen && (
        <ConfirmDialog
          title="Leave without saving?"
          message="Your changes to this skill haven't been saved and will be lost."
          confirmLabel="Leave"
          cancelLabel="Keep editing"
          closeLabel="Close"
          onConfirm={editor.confirmLeave}
          onCancel={editor.keepEditing}
        />
      )}
    </>
  );
}
