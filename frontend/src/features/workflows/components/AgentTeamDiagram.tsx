import { Icon } from "../../../components/Icon";
import type {
  OrchestrationSettings,
  WorkflowStepDraft,
  WorkflowTypeLimit,
  WorkflowTypeRole,
} from "../types";
import styles from "./AgentTeamDiagram.module.scss";
import { WorkflowStepCard } from "./WorkflowStepCard";

interface AgentTeamDiagramProps {
  title: string;
  /** What the workflow type does, in its own words. */
  description: string;
  settings: OrchestrationSettings;
  roles: WorkflowTypeRole[];
  limits: WorkflowTypeLimit[];
  nameOf: (agentId: string) => string;
}

function teamCard(agentId: string, key: string, name: string): WorkflowStepDraft {
  return {
    id: null,
    draftKey: key,
    type: "agent",
    title: name,
    subtitle: agentId,
    parallelAgentIds: [],
    outputVariable: "",
  };
}

/**
 * An orchestration workflow's team as a tree: the role agents (manager, orchestrator…) on top,
 * the participants they direct below, and the limits that bound the run underneath. Everything
 * comes from what the workflow type declares, so no type is named here. A type with no role
 * agents shows just its participants.
 */
export function AgentTeamDiagram({
  title,
  description,
  settings,
  roles,
  limits,
  nameOf,
}: AgentTeamDiagramProps) {
  const roleAgents = roles.flatMap((role) => {
    const agentId = settings.roles[role.field];
    return agentId ? [{ role, agentId }] : [];
  });
  const limitChips = limits.flatMap((limit) => {
    const value = settings.limits[limit.field];
    return value ? [{ field: limit.field, label: `${limit.name}: ${value}` }] : [];
  });
  const count = settings.participants.length;

  return (
    <div className={styles.diagram} role="group" aria-label={`${title}: agent team`}>
      <header className={styles.header}>
        <span className={styles.title}>{title}</span>
        <span className={styles.meta}>
          <Icon name="nav-workflows" size="xs" />
          {count} participant{count === 1 ? "" : "s"}
        </span>
        {description && <p className={styles.description}>{description}</p>}
      </header>

      {roleAgents.length > 0 && (
        <>
          <div className={styles.tier}>
            {roleAgents.map(({ role, agentId }) => (
              <div key={role.field} className={styles.role}>
                <WorkflowStepCard
                  step={teamCard(agentId, `role-${role.field}`, nameOf(agentId))}
                  runState="pending"
                  hasIssue={false}
                  isSelectable={false}
                  isSelected={false}
                  onSelect={() => undefined}
                  titleLabel={nameOf(agentId)}
                  performerLabel={role.name}
                />
                {role.description && <p className={styles.roleNote}>{role.description}</p>}
              </div>
            ))}
          </div>
          {count > 0 && <span className={styles.stem} aria-hidden="true" />}
        </>
      )}

      {count > 0 && (
        <ul className={styles.team} aria-label="Participants">
          {settings.participants.map((participant, index) => (
            <li key={index} className={roleAgents.length > 0 ? styles.member : styles.memberFlat}>
              <WorkflowStepCard
                step={teamCard(participant.agentId, `team-${index}`, nameOf(participant.agentId))}
                runState="pending"
                hasIssue={false}
                isSelectable={false}
                isSelected={false}
                onSelect={() => undefined}
                titleLabel={nameOf(participant.agentId)}
                performerLabel={participant.responsibility || `Participant ${index + 1}`}
              />
            </li>
          ))}
        </ul>
      )}

      {limitChips.length > 0 && (
        <ul className={styles.limits} aria-label="Run limits">
          {limitChips.map((chip) => (
            <li key={chip.field} className={styles.limit}>
              {chip.label}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
