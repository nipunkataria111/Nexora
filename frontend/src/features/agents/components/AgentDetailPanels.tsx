import { Badge } from "../../../components/Badge";
import { DefinitionList } from "../../../components/DefinitionList";
import { Panel } from "../../../components/Panel";
import { SummaryCard } from "../../../components/SummaryCard";
import { TextLink } from "../../../components/TextLink";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { describeUnusable } from "../../integrations";
import type { LlmConfigurationSummary } from "../../llmConfigurations";
import type { ToolSummary } from "../../tools";
import { AGENT_SCOPE_LABELS, describeLlmConnection } from "../agentLabels";
import { buildAgentSkillViewPath } from "../agentRoutes";
import type { AgentToolsState } from "../hooks/useAgentDetail";
import type { AgentDetail } from "../types";
import { AgentStatusBadge } from "./AgentStatusBadge";
import { SkillPreloadButton } from "./SkillPreloadButton";
import styles from "./AgentDetailPanels.module.scss";

interface AgentPanelProps {
  agent: AgentDetail;
}

interface AgentOverviewPanelProps extends AgentPanelProps {
  llmConfiguration: LlmConfigurationSummary | null;
  tools: AgentToolsState;
}

/** A mapped tool that can't be called right now stays listed, marked. */
function describeToolState(tool: ToolSummary) {
  if (tool.integration?.isAvailable === false) return <Badge tone="warning">Unavailable</Badge>;
  return tool.enabled ? undefined : <Badge tone="neutral">Disabled</Badge>;
}

/** The tools the agent can call, by name, with what each one calls. */
function AgentToolList({ tools }: { tools: AgentToolsState }) {
  if (tools.status === "loading") return <p className={styles.emptyText}>Loading tools…</p>;
  if (tools.status === "failed") {
    return <p className={styles.emptyText}>The tools couldn't be loaded. Refresh to try again.</p>;
  }
  if (tools.tools.length === 0) return <p className={styles.emptyText}>No tools mapped.</p>;
  return (
    <ul className={styles.rowList} aria-label="Tools">
      {tools.tools.map((tool) => (
        <li key={tool.id}>
          <SummaryCard
            icon="node-tool"
            title={tool.name || tool.id}
            subtitle={
              tool.integration
                ? describeUnusable(tool.integration.unavailableReason) || tool.integration.name
                : tool.target
            }
            trailing={describeToolState(tool)}
          />
        </li>
      ))}
    </ul>
  );
}

export function AgentOverviewPanel({ agent, llmConfiguration, tools }: AgentOverviewPanelProps) {
  return (
    <Panel title="Overview">
      <DefinitionList
        columns={2}
        items={[
          { term: "Description", description: agent.description || "—" },
          {
            term: "Status",
            description: <AgentStatusBadge status={agent.status} />,
          },
          { term: "Scope", description: AGENT_SCOPE_LABELS[agent.scope] },
        ]}
      />
      <h3 className={styles.subheading}>Model</h3>
      <SummaryCard
        icon="chip"
        title={agent.modelName || "No model selected"}
        subtitle={
          llmConfiguration ? describeLlmConnection(llmConfiguration) : "LLM configuration not found"
        }
        trailing={llmConfiguration?.isDefault ? <Badge tone="info">Default</Badge> : undefined}
      />
      <h3 className={styles.subheading}>Tools</h3>
      <AgentToolList tools={tools} />
    </Panel>
  );
}

export function AgentSkillPanel({ agent }: AgentPanelProps) {
  return (
    <Panel
      title="Skill"
      subtitle="The skill this agent uses. Defined in the Skill Library."
      headerActions={
        <TextLink to={ROUTE_PATHS.skillLibrary} hasArrow>
          Open Skill Library
        </TextLink>
      }
    >
      {agent.skills.length > 0 && (
        <p className={styles.preloadHint}>
          A preloaded skill is in the agent’s instructions from the first model call, so no call is
          spent loading it. Changes apply to new runs.
        </p>
      )}
      {agent.skills.length === 0 ? (
        <p className={styles.emptyText}>No skill assigned.</p>
      ) : (
        <ul className={styles.rowList}>
          {agent.skills.map((skill) => (
            <li key={skill.id} className={styles.borderedRow}>
              <span className={styles.rowTitleGroup}>
                <span className={styles.rowTitle}>{skill.name}</span>
                {skill.isAgentSpecificCopy && <Badge tone="info">Agent-specific copy</Badge>}
              </span>
              <span className={styles.rowActions}>
                <SkillPreloadButton agentId={agent.id} skill={skill} />
                <TextLink
                  to={buildAgentSkillViewPath(agent.id, skill.id)}
                  label={`View skill ${skill.name}`}
                >
                  View skill
                </TextLink>
              </span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
