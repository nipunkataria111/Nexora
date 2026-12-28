import type { ReactNode } from "react";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { Icon } from "../../../components/Icon";
import { StatusMessage } from "../../../components/StatusMessage";
import { joinClassNames } from "../../../utils/joinClassNames";
import type { SkillFile } from "../types";
import { SkillCodeEditor } from "./SkillCodeEditor";
import { SkillMarkdownPreview } from "./SkillMarkdownPreview";
import type { SkillTestState } from "../hooks/useSkillTest";
import styles from "./SkillWorkspace.module.scss";

const TEST_STATUS_BADGE: Record<
  SkillTestState["status"],
  { label: string; tone: "success" | "info" | "danger" }
> = {
  idle: { label: "Ready", tone: "success" },
  running: { label: "Running", tone: "info" },
  succeeded: { label: "Passed", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
};

interface SkillWorkspaceProps {
  files: readonly SkillFile[];
  activeFile: SkillFile | null;
  onSelectFile: (fileId: string) => void;
  /** Omit to show the files read-only (the View skill page). */
  onActiveFileChange?: (nextContent: string) => void;
  /** Extra controls under the file list, e.g. Upload file. */
  fileActions?: ReactNode;
  testState: SkillTestState;
  /** False until there's a saved skill to run. */
  canRunTest: boolean;
  onRunTest: () => void;
  isTestPanelOpen: boolean;
  onTestPanelToggle: () => void;
}

/** Files list, code pane and live preview with the Test Skill bar — shared by the skill view and editor. */
export function SkillWorkspace({
  files,
  activeFile,
  onSelectFile,
  onActiveFileChange,
  fileActions,
  testState,
  canRunTest,
  onRunTest,
  isTestPanelOpen,
  onTestPanelToggle,
}: SkillWorkspaceProps) {
  const isReadOnly = !onActiveFileChange;
  const lineCount = activeFile ? activeFile.content.split(/\r?\n/).length : 0;
  const testBadge = TEST_STATUS_BADGE[testState.status];

  return (
    <div className={styles.workspace}>
      <section className={styles.editorCard} aria-label="Skill files">
        <div className={styles.filesPane}>
          <p className={styles.filesLabel} id="skill-files-label">
            Files
          </p>
          <ul className={styles.fileList} aria-labelledby="skill-files-label">
            {files.map((file) => (
              <li key={file.id} className={styles.fileItem}>
                <button
                  type="button"
                  aria-current={file.id === activeFile?.id ? "true" : undefined}
                  className={joinClassNames(
                    styles.fileButton,
                    file.id === activeFile?.id && styles.fileButtonActive,
                  )}
                  onClick={() => onSelectFile(file.id)}
                >
                  <Icon name="file" size="sm" />
                  <span className={styles.fileName}>{file.name}</span>
                  {file.isLocked && !isReadOnly && (
                    <span title="The skill's only file — it can't be renamed or removed">
                      <Icon name="lock" size="xs" className={styles.lockIcon} />
                    </span>
                  )}
                </button>
              </li>
            ))}
          </ul>
          {fileActions && <div className={styles.fileActions}>{fileActions}</div>}
        </div>

        <div className={styles.codePane}>
          {activeFile ? (
            <>
              <div className={styles.codeTabs}>
                <span className={styles.codeTab}>{activeFile.name}</span>
              </div>
              <div className={styles.codeMeta}>
                <span>
                  {isReadOnly ? "Viewing: " : "Editing: "}
                  <code className={styles.codeFileName}>{activeFile.name}</code>
                </span>
                <span className={styles.lineCount}>{`${lineCount} lines`}</span>
              </div>
              <div className={styles.codeBody}>
                <SkillCodeEditor
                  fileName={activeFile.name}
                  value={activeFile.content}
                  onChange={onActiveFileChange}
                />
              </div>
            </>
          ) : (
            <p className={styles.noFile}>Select a file to view.</p>
          )}
        </div>
      </section>

      <section className={styles.previewCard} aria-labelledby="skill-preview-title">
        <h2 id="skill-preview-title" className={styles.previewHeader}>
          {`Preview — ${activeFile?.name ?? ""}`}
        </h2>
        <div className={styles.previewBody}>
          {activeFile && activeFile.name.toLowerCase().endsWith(".md") ? (
            <SkillMarkdownPreview content={activeFile.content} />
          ) : (
            <pre className={styles.plainPreview}>{activeFile?.content}</pre>
          )}
        </div>

        <div className={styles.testBar}>
          <div className={styles.testBarRow}>
            <button
              type="button"
              className={styles.testToggle}
              aria-expanded={isTestPanelOpen}
              aria-controls="skill-test-output"
              onClick={onTestPanelToggle}
            >
              <Icon
                name="chevron-right"
                size="md"
                className={joinClassNames(
                  styles.toggleChevron,
                  isTestPanelOpen && styles.toggleChevronOpen,
                )}
              />
              <Icon name="flask" size="md" />
              Test Skill
            </button>
            <Badge tone={testBadge.tone}>{testBadge.label}</Badge>
            <Button
              variant="primary"
              size="sm"
              leadingIcon="play"
              className={styles.runButton}
              disabled={!canRunTest}
              isLoading={testState.status === "running"}
              onClick={onRunTest}
            >
              Run test
            </Button>
          </div>
          {isTestPanelOpen && (
            <div id="skill-test-output" className={styles.testOutput} aria-live="polite">
              {testState.status === "idle" && (
                <p className={styles.testHint}>
                  Runs the saved version of this skill. Save first to include your edits.
                </p>
              )}
              {testState.status === "running" && (
                <StatusMessage tone="loading" message="Running test…" />
              )}
              {testState.status === "succeeded" && (
                <SkillMarkdownPreview content={testState.output} showFrontMatter={false} />
              )}
              {testState.status === "failed" && (
                <StatusMessage
                  tone="error"
                  message={testState.message}
                  retryLabel="Try again"
                  onRetry={onRunTest}
                />
              )}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
