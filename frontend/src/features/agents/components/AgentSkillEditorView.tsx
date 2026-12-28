import { useRef, useState, type ChangeEvent } from "react";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { StatusMessage } from "../../../components/StatusMessage";
import { ALLOWED_SKILL_FILE_EXTENSIONS, SkillWorkspace } from "../../skills";
import { PageHeader, type BreadcrumbItem } from "../../../layouts/AppShell/PageHeader";
import { useAgentSkillEditor } from "../hooks/useAgentSkillEditor";
import styles from "./AgentSkillEditorView.module.scss";

interface AgentSkillEditorViewProps {
  agentId: string | null;
  /** Trail up to and including "Agents". */
  parentBreadcrumbTrail: readonly BreadcrumbItem[];
  editorBreadcrumbLabel: string;
}

export function AgentSkillEditorView({
  agentId,
  parentBreadcrumbTrail,
  editorBreadcrumbLabel,
}: AgentSkillEditorViewProps) {
  const {
    skill,
    skillName,
    agentName,
    isLoading,
    files,
    activeFile,
    selectFile,
    updateActiveFileContent,
    uploadFile,
    isDirty,
    testState,
    canRunTest,
    runTest,
    isTestPanelOpen,
    toggleTestPanel,
    discardChanges,
    saveCopy,
    goBack,
    editorPath,
    returnState,
  } = useAgentSkillEditor(agentId);
  const uploadInputRef = useRef<HTMLInputElement>(null);
  const [isLeaveConfirmOpen, setIsLeaveConfirmOpen] = useState(false);

  const breadcrumbTrail: BreadcrumbItem[] = [
    ...parentBreadcrumbTrail,
    { label: editorBreadcrumbLabel, to: editorPath, state: returnState },
    "Edit skill for this agent",
  ];

  function handleUpload(event: ChangeEvent<HTMLInputElement>) {
    const [selectedFile] = Array.from(event.target.files ?? []);
    if (selectedFile) uploadFile(selectedFile);
    event.target.value = "";
  }

  if (isLoading || !skill) {
    return (
      <>
        <PageHeader breadcrumbTrail={breadcrumbTrail} title="Edit skill" />
        <div className={styles.loadingCard}>
          <StatusMessage tone="loading" message="Loading skill…" />
        </div>
      </>
    );
  }

  const ownerLabel = agentName.trim() || "this agent";

  return (
    <>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title={skillName}
        titleAdornment={<Badge tone="info">Agent-Specific Copy</Badge>}
        description={`For ${ownerLabel} only · copied from Skill Library ${skill.name} ${skill.version}. The original is never changed.`}
        actions={
          <>
            <Button
              variant="ghost"
              leadingIcon="arrow-left"
              onClick={() => (isDirty ? setIsLeaveConfirmOpen(true) : goBack())}
            >
              Back
            </Button>
            <Button leadingIcon="close" onClick={discardChanges} disabled={!isDirty}>
              Discard Changes
            </Button>
            <Button leadingIcon="flask" disabled={!canRunTest} onClick={runTest}>
              Test Skill
            </Button>
            <Button variant="primary" leadingIcon="save" onClick={saveCopy}>
              Save as Agent Copy
            </Button>
          </>
        }
      />

      <SkillWorkspace
        files={files}
        activeFile={activeFile}
        onSelectFile={selectFile}
        onActiveFileChange={updateActiveFileContent}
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
        testState={testState}
        canRunTest={canRunTest}
        onRunTest={runTest}
        isTestPanelOpen={isTestPanelOpen}
        onTestPanelToggle={toggleTestPanel}
      />

      {isLeaveConfirmOpen && (
        <ConfirmDialog
          title="Leave without saving?"
          message="Your edits to this agent-specific copy haven't been saved and will be lost."
          confirmLabel="Leave"
          cancelLabel="Keep editing"
          closeLabel="Close"
          onConfirm={goBack}
          onCancel={() => setIsLeaveConfirmOpen(false)}
        />
      )}
    </>
  );
}
