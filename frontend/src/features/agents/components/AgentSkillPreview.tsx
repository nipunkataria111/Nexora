import { useMemo } from "react";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { Icon } from "../../../components/Icon";
import { Panel } from "../../../components/Panel";
import {
  parseSkillMarkdown,
  SKILL_ENTRY_FILE_NAME,
  SKILL_OUTPUT_FORMAT_LABELS,
  SkillFrontMatterCard,
  type SkillDetail,
} from "../../skills";
import type { AgentSkillCopy } from "../types";
import styles from "./AgentSkillPreview.module.scss";

interface AgentSkillPreviewProps {
  skill: SkillDetail | null;
  skillCopy: AgentSkillCopy | null;
  /** The agent uses its own copy: edited in this draft, or saved earlier (then `skill` is it). */
  isAgentCopy?: boolean;
  onEditForAgent: () => void;
}

export function AgentSkillPreview({
  skill,
  skillCopy,
  isAgentCopy = skillCopy !== null,
  onEditForAgent,
}: AgentSkillPreviewProps) {
  const files = skillCopy?.files ?? skill?.files ?? [];
  const entryFile = files.find((file) => file.name === SKILL_ENTRY_FILE_NAME) ?? files[0] ?? null;
  const frontMatter = useMemo(
    () => (entryFile ? parseSkillMarkdown(entryFile.content).frontMatter : []),
    [entryFile],
  );
  const statusBadge = skill?.status === "active" ? <Badge tone="success">Active</Badge> : null;

  return (
    <Panel
      title="Selected skill preview"
      subtitle={
        skill
          ? "Agents reference the Skill Library original unless you make an agent-specific copy."
          : "Choose a skill above to preview it."
      }
      headerActions={
        <>
          {skill &&
            (isAgentCopy ? (
              <Badge tone="info">Agent-specific copy</Badge>
            ) : (
              <Badge tone="neutral">Using original</Badge>
            ))}
          <Button
            variant="primary"
            leadingIcon="pencil-inverse"
            disabled={!skill}
            onClick={onEditForAgent}
          >
            Edit for This Agent
          </Button>
        </>
      }
    >
      {!skill ? (
        <p className={styles.emptyState}>
          <Icon name="eye-input" size="lg" className={styles.emptyIcon} />
          No skill selected. Its description, files and SKILL.md preview will appear here.
        </p>
      ) : (
        <div className={styles.columns}>
          <div className={styles.summary}>
            <p className={styles.skillTitle}>
              <span className={styles.skillName}>{skill.name}</span>
              <Badge tone="info">{skill.version}</Badge>
              {statusBadge}
            </p>
            <p className={styles.skillDescription}>{skill.description}</p>
            <dl className={styles.facts}>
              <div>
                <dt className={styles.factTerm}>Files</dt>
                <dd className={styles.fileChips}>
                  {files.map((file) => (
                    <Badge key={file.id} tone="neutral">
                      {file.name}
                    </Badge>
                  ))}
                </dd>
              </div>
              <div>
                <dt className={styles.factTerm}>Output</dt>
                <dd className={styles.factValue}>
                  {SKILL_OUTPUT_FORMAT_LABELS[skill.outputFormat]}
                </dd>
              </div>
            </dl>
          </div>

          <div className={styles.filePanel}>
            <p className={styles.filePanelHeader}>
              <span className={styles.filePanelName}>{SKILL_ENTRY_FILE_NAME}</span>
              <span className={styles.filePanelMeta}>
                {isAgentCopy ? "Agent-specific copy" : "Read-only"} · {SKILL_ENTRY_FILE_NAME}
              </span>
            </p>
            <div className={styles.filePanelBody}>
              <SkillFrontMatterCard entries={frontMatter} />
            </div>
          </div>
        </div>
      )}
    </Panel>
  );
}
