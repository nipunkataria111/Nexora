import { useNavigate } from "react-router";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { StatusMessage } from "../../../components/StatusMessage";
import { TextLink } from "../../../components/TextLink";
import { SkillWorkspace } from "../../skills";
import { PageHeader, type BreadcrumbItem } from "../../../layouts/AppShell/PageHeader";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { buildAgentDetailPath, buildAgentEditorPath } from "../agentRoutes";
import { useAgentSkillView } from "../hooks/useAgentSkillView";
import styles from "./AgentSkillView.module.scss";

interface AgentSkillViewProps {
  agentId: string;
  skillId: string;
  /** Trail up to and including "Agents". */
  parentBreadcrumbTrail: readonly BreadcrumbItem[];
}

/** Opens an agent's skill in the same files / code / preview layout as the skill editor, read-only. */
export function AgentSkillView({ agentId, skillId, parentBreadcrumbTrail }: AgentSkillViewProps) {
  const navigate = useNavigate();
  const {
    agent,
    skillReference,
    skill,
    skillCopy,
    isLoading,
    isAgentNotFound,
    isSkillNotAssigned,
    errorMessage,
    reload,
    files,
    activeFile,
    selectFile,
    testState,
    canRunTest,
    runTest,
    isTestPanelOpen,
    toggleTestPanel,
  } = useAgentSkillView(agentId, skillId);

  const agentSkillTabPath = buildAgentDetailPath(agentId, "skill");
  const skillName = skill?.name || skillReference?.name || "Skill";
  const breadcrumbTrail: BreadcrumbItem[] = [
    ...parentBreadcrumbTrail,
    ...(agent ? [{ label: agent.name, to: agentSkillTabPath }] : []),
    skillName,
  ];

  if (!agent || !skillReference || isLoading || errorMessage) {
    return (
      <>
        <PageHeader breadcrumbTrail={breadcrumbTrail} title={skillName} />
        <div className={styles.statusCard}>
          {isAgentNotFound ? (
            <p className={styles.notFound}>
              This agent doesn’t exist or was deleted.{" "}
              <TextLink to={ROUTE_PATHS.agents}>Back to agents</TextLink>
            </p>
          ) : isSkillNotAssigned ? (
            <p className={styles.notFound}>
              This skill isn’t assigned to {agent?.name}.{" "}
              <TextLink to={agentSkillTabPath}>Back to the agent</TextLink>
            </p>
          ) : errorMessage ? (
            <StatusMessage
              tone="error"
              message={errorMessage}
              retryLabel="Try again"
              onRetry={reload}
            />
          ) : (
            <StatusMessage tone="loading" message="Loading skill…" />
          )}
        </div>
      </>
    );
  }

  const version = skillCopy?.baseSkillVersion ?? skill?.version ?? "";
  const description = skillCopy
    ? `${agent.name}’s own copy of ${skillName} ${version}. Read-only — edit the agent to change it.`
    : `${skillName} ${version} from the Skill Library. Read-only.`;

  return (
    <>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title={skillName}
        titleAdornment={
          skillCopy ? (
            <Badge tone="info">Agent-Specific Copy</Badge>
          ) : (
            <Badge tone="neutral">Skill Library</Badge>
          )
        }
        description={description}
        actions={
          <>
            <Button
              variant="ghost"
              leadingIcon="arrow-left"
              onClick={() => navigate(agentSkillTabPath)}
            >
              Back
            </Button>
            <Button leadingIcon="pencil" onClick={() => navigate(buildAgentEditorPath(agentId))}>
              Edit agent
            </Button>
            <Button leadingIcon="flask" disabled={!canRunTest} onClick={runTest}>
              Test Skill
            </Button>
          </>
        }
      />

      <SkillWorkspace
        files={files}
        activeFile={activeFile}
        onSelectFile={selectFile}
        testState={testState}
        canRunTest={canRunTest}
        onRunTest={runTest}
        isTestPanelOpen={isTestPanelOpen}
        onTestPanelToggle={toggleTestPanel}
      />
    </>
  );
}
