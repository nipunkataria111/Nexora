import { Icon } from "../../../../components/Icon";
import { joinClassNames } from "../../../../utils/joinClassNames";
import { useAgentSkillNames } from "../../hooks/useAgentSkillNames";
import {
  describeActivityEvent,
  findAgentEntry,
  type AgentActivity,
  resolveAgentInputs,
  summarizeActivity,
  type ActivityEvent,
  type ActivityStatus,
  type RunActivityStatus,
  type TokenUsage,
} from "../../liveActivity/runActivity";
import type {
  HumanResponse,
  NamedApproval,
  NamedInputRequest,
} from "../../humanInput/humanResponses";
import { OutputMarkdown } from "../OutputMarkdown/OutputMarkdown";
import { StructuredValue } from "../StructuredValue/StructuredValue";
import { HumanRequests, HumanResponseFields, type HumanRequestHandlers } from "./HumanRequests";
import styles from "./RunActivity.module.scss";

interface RunActivityProps {
  events: readonly ActivityEvent[];
  /** True while the run executes: running items spin and the latest event is announced. */
  live: boolean;
  /** What the event source is doing while there is nothing to show, e.g. why it's empty. */
  note?: string | null;
  /** What the person typed for this run: the first agent's input. */
  request?: string;
  /** Decisions and answers the person gave the agents, shown with each agent. */
  responses?: readonly HumanResponse[];
  /** What the agents are waiting on now (live only), shown right under the agent that asked. */
  humanRequests?: HumanRequestHandlers;
}

interface AgentRequests {
  approvals: NamedApproval[];
  inputRequests: NamedInputRequest[];
  responses: HumanResponse[];
}

/**
 * Hands each request to the agent entry at work for it (`findAgentEntry`), and each response to
 * the entry it was given to. Anything that matches no entry shown is returned as `rest`.
 */
function assignToAgents(
  agents: readonly AgentActivity[],
  approvals: readonly NamedApproval[],
  inputRequests: readonly NamedInputRequest[],
  responses: readonly HumanResponse[],
): { byAgent: AgentRequests[]; rest: AgentRequests } {
  const empty = (): AgentRequests => ({ approvals: [], inputRequests: [], responses: [] });
  const byAgent = agents.map(empty);
  const rest = empty();
  const slotOf = (agent: AgentActivity | undefined) => {
    const index = agent ? agents.indexOf(agent) : -1;
    return index >= 0 ? byAgent[index] : rest;
  };
  approvals.forEach((approval) =>
    slotOf(findAgentEntry(agents, approval.agentId)).approvals.push(approval),
  );
  inputRequests.forEach((request) =>
    slotOf(findAgentEntry(agents, request.agentId)).inputRequests.push(request),
  );
  responses.forEach((response) => {
    const pinned = response.activityKey
      ? agents.find((agent) => agent.key === response.activityKey)
      : undefined;
    slotOf(pinned ?? findAgentEntry(agents, response.agentId)).responses.push(response);
  });
  return { byAgent, rest };
}

const STATUS_LABELS: Record<ActivityStatus, string> = {
  running: "Running",
  completed: "Completed",
  failed: "Failed",
};

const RUN_STATUS_LABELS: Record<RunActivityStatus, string> = {
  running: "Running",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
  interrupted: "Interrupted",
  awaiting_approval: "Waiting for approval",
  awaiting_input: "Waiting for your input",
};

function StatusIcon({ status, live }: { status: ActivityStatus; live: boolean }) {
  if (status === "completed") {
    return <Icon name="check-circle" size="sm" className={styles.completedIcon} />;
  }
  if (status === "failed") {
    return <Icon name="alert-triangle" size="sm" className={styles.failedIcon} />;
  }
  return (
    <Icon
      name="loader"
      size="sm"
      className={joinClassNames(styles.runningIcon, live && styles.spinner)}
    />
  );
}

function formatDuration(durationMs: number): string {
  if (durationMs < 1000) return `${Math.round(durationMs)} ms`;
  if (durationMs < 60_000) return `${(durationMs / 1000).toFixed(1)} s`;
  const seconds = Math.round(durationMs / 1000);
  return `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

const NUMBER_FORMAT = new Intl.NumberFormat();
const PREVIEW_LENGTH = 90;

/** The first line of a text, without markdown markers, short enough for a summary line. */
function preview(text: string): string {
  const firstLine =
    text
      .split("\n")
      .map((line) =>
        line
          .replace(/^[#>*\-\s|]+/, "")
          .replace(/[*_`|]/g, "")
          .trim(),
      )
      .find(Boolean) ?? "";
  return firstLine.length > PREVIEW_LENGTH ? `${firstLine.slice(0, PREVIEW_LENGTH)}…` : firstLine;
}

/** "1,234 tokens (1,000 in · 234 out)", or "" when nothing was reported. */
function formatUsage(usage: TokenUsage | null): string {
  if (!usage) return "";
  const parts = [
    usage.inputTokens !== null ? `${NUMBER_FORMAT.format(usage.inputTokens)} in` : "",
    usage.outputTokens !== null ? `${NUMBER_FORMAT.format(usage.outputTokens)} out` : "",
  ].filter(Boolean);
  if (usage.totalTokens === null) return `Tokens: ${parts.join(" · ")}`;
  const total = `${NUMBER_FORMAT.format(usage.totalTokens)} tokens`;
  return parts.length > 0 ? `${total} (${parts.join(" · ")})` : total;
}

/** Model, tokens and time taken, as far as they're known. */
function Metrics({
  usage,
  durationMs,
  model = "",
  label,
}: {
  usage: TokenUsage | null;
  durationMs: number | null;
  model?: string;
  label: string;
}) {
  const items = [
    model,
    formatUsage(usage),
    durationMs !== null ? formatDuration(durationMs) : "",
  ].filter(Boolean);
  if (items.length === 0) return null;
  return (
    <ul className={styles.metrics} aria-label={label}>
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
}

function formatTime(occurredAt: string): string {
  const date = new Date(occurredAt);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString();
}

/**
 * What a workflow run's agents are doing: each agent with its status, skills, tool calls and
 * output, plus the full event timeline. Shown live while the run executes and kept, collapsed,
 * with the message that reports the run.
 */
export function RunActivity({
  events,
  live,
  note = null,
  request = "",
  responses = [],
  humanRequests,
}: RunActivityProps) {
  const summary = summarizeActivity(events);
  const { byAgent, rest } = assignToAgents(
    summary.agents,
    humanRequests?.approvals ?? [],
    humanRequests?.inputRequests ?? [],
    responses,
  );
  const restAgentName =
    rest.approvals[0]?.agentName || rest.inputRequests[0]?.agentName || "An agent";
  const inputs = resolveAgentInputs(summary.agents, request);
  const skillsByAgent = useAgentSkillNames(
    summary.agents.map((agent) => agent.agentId).filter(Boolean),
  );
  const latest = events.at(-1);

  return (
    <section className={styles.activity} aria-label="Workflow activity">
      <header className={styles.header}>
        <span className={styles.title}>{live ? "Live activity" : "Workflow activity"}</span>
        {events.length > 0 && (
          <span className={styles.runStatus}>{RUN_STATUS_LABELS[summary.status]}</span>
        )}
      </header>
      {events.length > 0 && (
        <Metrics
          usage={summary.usage}
          durationMs={summary.durationMs}
          label="Usage of the workflow"
        />
      )}

      {events.length === 0 ? (
        <p className={styles.empty}>
          Waiting for the first update from the workflow…
          {note && <span className={styles.note}>{note}</span>}
        </p>
      ) : (
        <>
          {summary.agents.length > 0 && (
            <ol className={styles.agents} aria-label="Agents">
              {summary.agents.map((agent, index) => {
                const input = inputs[index];
                const skills = [
                  ...new Set([...(skillsByAgent[agent.agentId] ?? []), ...agent.skillsUsed]),
                ];
                // A step the events name no agent for is shown by its step id.
                const name =
                  agent.agentName || agent.agentId || `Workflow step ${agent.stepId}`.trim();
                return (
                  <li key={agent.key} className={styles.agent}>
                    <div className={styles.agentHeader}>
                      <StatusIcon status={agent.status} live={live} />
                      <span className={styles.agentName}>{name}</span>
                      <span className={joinClassNames(styles.badge, styles[agent.status])}>
                        {STATUS_LABELS[agent.status]}
                      </span>
                    </div>
                    <Metrics
                      usage={agent.usage}
                      durationMs={agent.durationMs}
                      model={agent.model}
                      label={`Usage of ${name}`}
                    />
                    {agent.detail && <p className={styles.failure}>{agent.detail}</p>}
                    <dl className={styles.fields}>
                      <div className={styles.field}>
                        <dt>Input:</dt>
                        <dd>
                          {input ? (
                            <details className={styles.output}>
                              <summary>{preview(input)}</summary>
                              <div className={styles.outputBody}>
                                <OutputMarkdown content={input} />
                              </div>
                            </details>
                          ) : (
                            <span className={styles.muted}>
                              {index > 0 && agent.status === "running" ? "Waiting…" : "Not known"}
                            </span>
                          )}
                        </dd>
                      </div>
                      <div className={styles.field}>
                        <dt>Skills:</dt>
                        <dd>
                          {skills.length > 0 ? (
                            <ul className={styles.skills} aria-label={`Skills of ${name}`}>
                              {skills.map((skill) => (
                                <li key={skill} className={styles.skill}>
                                  {skill}
                                </li>
                              ))}
                            </ul>
                          ) : (
                            <span className={styles.muted}>None</span>
                          )}
                        </dd>
                      </div>
                      {agent.toolCalls.length > 0 ? (
                        <div className={styles.field}>
                          <dt className={styles.visuallyHidden}>Tool calls</dt>
                          <dd>
                            <ul className={styles.toolCalls} aria-label={`Tool calls of ${name}`}>
                              {agent.toolCalls.map((call) => {
                                const hasDetails = Boolean(call.arguments || call.result);
                                const line = (
                                  <>
                                    <span className={styles.fieldLabel}>Tool Call:</span>
                                    <code>{call.toolName}</code>
                                    <StatusIcon status={call.status} live={live} />
                                    <span className={styles.muted}>
                                      {STATUS_LABELS[call.status].toLowerCase()}
                                      {call.durationMs !== null
                                        ? ` · ${formatDuration(call.durationMs)}`
                                        : ""}
                                      {call.detail ? `: ${call.detail}` : ""}
                                    </span>
                                  </>
                                );
                                return (
                                  <li key={call.key}>
                                    {hasDetails ? (
                                      <details className={styles.toolDetails}>
                                        <summary className={styles.toolCall}>{line}</summary>
                                        {call.arguments && (
                                          <>
                                            <span className={styles.label}>Arguments</span>
                                            <StructuredValue
                                              text={call.arguments}
                                              label={`${call.toolName} arguments`}
                                            />
                                          </>
                                        )}
                                        {call.result && (
                                          <>
                                            <span className={styles.label}>Result</span>
                                            <StructuredValue
                                              text={call.result}
                                              label={`${call.toolName} result`}
                                            />
                                          </>
                                        )}
                                      </details>
                                    ) : (
                                      <div className={styles.toolCall}>{line}</div>
                                    )}
                                  </li>
                                );
                              })}
                            </ul>
                          </dd>
                        </div>
                      ) : (
                        <div className={styles.field}>
                          <dt>Tool Call:</dt>
                          <dd className={styles.muted}>
                            {agent.status === "running" ? "None yet" : "None reported"}
                          </dd>
                        </div>
                      )}
                      <HumanResponseFields responses={byAgent[index].responses} />
                      <div className={styles.field}>
                        <dt>Output:</dt>
                        <dd>
                          {agent.output ? (
                            <details
                              className={styles.output}
                              open={live && agent.status === "completed"}
                            >
                              <summary>{preview(agent.output)}</summary>
                              <div className={styles.outputBody}>
                                <OutputMarkdown content={agent.output} />
                              </div>
                            </details>
                          ) : (
                            <span className={styles.muted}>
                              {agent.status === "running" ? "Working…" : "None"}
                            </span>
                          )}
                        </dd>
                      </div>
                    </dl>
                    {humanRequests && (
                      <HumanRequests
                        agentName={name}
                        approvals={byAgent[index].approvals}
                        inputRequests={byAgent[index].inputRequests}
                        handlers={humanRequests}
                      />
                    )}
                  </li>
                );
              })}
            </ol>
          )}

          {rest.responses.length > 0 && (
            <dl className={styles.fields} aria-label="Your responses">
              <HumanResponseFields responses={rest.responses} />
            </dl>
          )}
          {humanRequests && (
            <HumanRequests
              agentName={restAgentName}
              approvals={rest.approvals}
              inputRequests={rest.inputRequests}
              handlers={humanRequests}
            />
          )}

          <details className={styles.timeline}>
            <summary>
              {events.length} {events.length === 1 ? "event" : "events"}
              {live && latest ? ` · latest: ${describeActivityEvent(latest)}` : ""}
            </summary>
            <ol>
              {events.map((event) => (
                <li key={event.id}>
                  <time className={styles.muted}>{formatTime(event.occurredAt)}</time>{" "}
                  {describeActivityEvent(event)}
                </li>
              ))}
            </ol>
          </details>
        </>
      )}
    </section>
  );
}
