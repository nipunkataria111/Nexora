import { useState } from "react";
import { DefinitionList } from "../../../components/DefinitionList";
import { Panel } from "../../../components/Panel";
import { formatDate } from "../../../utils/formatters";
import { useSkillTest } from "../hooks/useSkillTest";
import { describeSkillCategory } from "../skillLabels";
import { SKILL_ENTRY_FILE_NAME, type SkillDetail } from "../types";
import { SkillStatusBadge } from "./SkillStatusBadge";
import styles from "./SkillDetailSections.module.scss";
import { SkillWorkspace } from "./SkillWorkspace";

interface SkillSectionProps {
  skill: SkillDetail;
}

/** Overview card (Figma 40:15322, trimmed to category, status, last updated and description). */
export function SkillOverviewPanel({ skill }: SkillSectionProps) {
  return (
    <Panel title="Overview">
      <DefinitionList
        columns={3}
        items={[
          { term: "Category", description: describeSkillCategory(skill.category) },
          {
            term: "Status",
            description: <SkillStatusBadge status={skill.status} />,
          },
          { term: "Last updated", description: formatDate(skill.updatedAt) },
        ]}
      />
      <div className={styles.block}>
        <h3 className={styles.blockTitle}>Description</h3>
        <p className={styles.blockText}>{skill.description}</p>
      </div>
    </Panel>
  );
}

/** Read-only skill files with the test panel, as in the Skill Editor workspace. */
export function SkillFilesSection({ skill }: SkillSectionProps) {
  const [selectedFileId, setSelectedFileId] = useState<string | null>(null);
  const activeFile =
    skill.files.find((file) => file.id === selectedFileId) ??
    skill.files.find((file) => file.name === SKILL_ENTRY_FILE_NAME) ??
    skill.files[0] ??
    null;
  const skillTest = useSkillTest(skill.id);

  return (
    <SkillWorkspace
      files={skill.files}
      activeFile={activeFile}
      onSelectFile={setSelectedFileId}
      testState={skillTest.testState}
      canRunTest={skillTest.canRunTest}
      onRunTest={skillTest.runTest}
      isTestPanelOpen={skillTest.isTestPanelOpen}
      onTestPanelToggle={skillTest.toggleTestPanel}
    />
  );
}
