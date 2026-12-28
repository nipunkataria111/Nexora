import { Badge } from "../../../components/Badge";
import type { AgentSkillReference } from "../types";
import styles from "./AgentSkillsSummary.module.scss";

interface AgentSkillsSummaryProps {
  skills: readonly AgentSkillReference[];
}

/** First skill name plus a "+N" chip for the rest (e.g. "PRD Analysis +1"). */
export function AgentSkillsSummary({ skills }: AgentSkillsSummaryProps) {
  const [primarySkill, ...additionalSkills] = skills;
  if (!primarySkill) return <span className={styles.empty}>No skill</span>;

  return (
    <span className={styles.summary}>
      <span>{primarySkill.name}</span>
      {additionalSkills.length > 0 && (
        <span title={additionalSkills.map((skill) => skill.name).join(", ")}>
          <Badge tone="neutral">{`+${additionalSkills.length}`}</Badge>
        </span>
      )}
    </span>
  );
}
