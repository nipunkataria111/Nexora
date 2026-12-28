import { useId, type ReactNode } from "react";
import { Badge } from "../../../components/Badge";
import { DefinitionList } from "../../../components/DefinitionList";
import { Icon, type IconName } from "../../../components/Icon";
import { formatInteger } from "../../../utils/formatters";
import { joinClassNames } from "../../../utils/joinClassNames";
import {
  formatClockTime,
  formatElapsed,
  STEP_STATUS_DISPLAY,
  type StatusDisplay,
} from "../historyLabels";
import type { JournalReference, JournalStep, JournalStepStatus, JournalToolCall } from "../types";
import { ValueBlock } from "./ValueBlock";
import { JournalEventList } from "./JournalEventList";
import styles from "./JournalStepCard.module.scss";
import { VariableList } from "./VariableList";

const STATUS_ICONS: Record<JournalStepStatus, IconName> = {
  completed: "check",
  failed: "close",
  running: "loader",
  skipped: "arrow-right",
  incomplete: "alert-triangle",
};

const TOOL_STATUS_DISPLAY: Record<JournalToolCall["status"], StatusDisplay> = {
  running: { label: "Running", tone: "info" },
  completed: { label: "Completed", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
};

function StepMarker({ status }: { status: JournalStepStatus }) {
  return (
    <span className={joinClassNames(styles.marker, styles[`marker-${status}`])} aria-hidden="true">
      <Icon
        name={STATUS_ICONS[status]}
        size="xs"
        className={status === "running" ? styles.spinner : undefined}
      />
    </span>
  );
}

interface SectionProps {
  title: string;
  count?: number;
  /** Open on first render; the reader's later choice is kept by the browser's <details>. */
  isOpenByDefault?: boolean;
  children: ReactNode;
}

function Section({ title, count, isOpenByDefault = false, children }: SectionProps) {
  return (
    <details className={styles.section} open={isOpenByDefault}>
      <summary className={styles.sectionSummary}>
        <Icon name="chevron-right" size="sm" className={styles.sectionChevron} />
        {title}
        {count !== undefined && <span className={styles.count}>{count}</span>}
      </summary>
      <div className={styles.sectionBody}>{children}</div>
    </details>
  );
}

function AgentTexts({
  texts,
  agentNames,
  skipTexts,
}: {
  texts: readonly string[];
  agentNames: readonly string[];
  /** Texts shown elsewhere (as a variable), so they are not repeated here. */
  skipTexts?: ReadonlySet<string>;
}) {
  return texts.map((text, textIndex) =>
    skipTexts?.has(text) ? null : (
      // One text per agent, in the agents' order, so position identifies it.
      <div key={textIndex} className={styles.agentText}>
        {texts.length > 1 && (
          <span className={styles.agentLabel}>
            {agentNames[textIndex] ?? `Agent ${textIndex + 1}`}
          </span>
        )}
        <ValueBlock value={text} />
      </div>
    ),
  );
}

function ReferenceList({ references }: { references: readonly JournalReference[] }) {
  return (
    <ul className={styles.plainList}>
      {references.map((reference) => (
        <li key={reference.id} className={styles.listRow}>
          <span className={styles.mono}>{reference.name}</span>
          {reference.name !== reference.id && (
            <span className={styles.metaText}>{reference.id}</span>
          )}
        </li>
      ))}
    </ul>
  );
}

interface JournalStepCardProps {
  step: JournalStep;
  isExpanded: boolean;
  onToggle: () => void;
}

/** One step of a run: a summary row that expands to its input, output, tools and raw events. */
export function JournalStepCard({ step, isExpanded, onToggle }: JournalStepCardProps) {
  const bodyId = useId();
  const statusDisplay = STEP_STATUS_DISPLAY[step.status];
  // Only agent steps call a model, so only they have tokens to report.
  const isAgentStep = step.stepType.toLowerCase().includes("agent") || step.agentNames.length > 0;
  // An agent text that a workflow variable already holds is shown there, under the variable's name.
  const variableValues = new Set(step.output.map((variable) => variable.value));
  const outputCount =
    step.agentOutput.filter((text) => !variableValues.has(text)).length + step.output.length;
  const usageItems = [
    step.tokenUsage && {
      term: "Input tokens",
      description: formatInteger(step.tokenUsage.inputTokens),
    },
    step.tokenUsage && {
      term: "Output tokens",
      description: formatInteger(step.tokenUsage.outputTokens),
    },
    step.tokenUsage && {
      term: "Total tokens",
      description: formatInteger(step.tokenUsage.totalTokens),
    },
    step.executionSeconds !== null && {
      term: "Agent time",
      description: formatElapsed(step.executionSeconds),
    },
  ].filter((item) => item !== null && item !== false);
  // The step's internal id (`step-draft-…`) means nothing to a reader, so only its type is shown.
  const subtitle = step.stepType;

  return (
    <li className={joinClassNames(styles.step, styles[`step-${step.status}`])}>
      <StepMarker status={step.status} />
      <div className={styles.card}>
        <button
          type="button"
          className={styles.header}
          aria-expanded={isExpanded}
          aria-controls={isExpanded ? bodyId : undefined}
          onClick={onToggle}
        >
          <span className={styles.titleBlock}>
            <span className={styles.title}>
              <span className={styles.position}>Step {step.position}</span>
              {step.name}
            </span>
            {subtitle && <span className={styles.subtitle}>{subtitle}</span>}
          </span>
          <span className={styles.meta}>
            <Badge tone={statusDisplay.tone}>{statusDisplay.label}</Badge>
            {step.tokenUsage && (
              <span
                className={styles.metaText}
                title={`Input ${formatInteger(step.tokenUsage.inputTokens)} · Output ${formatInteger(step.tokenUsage.outputTokens)}`}
              >
                {formatInteger(step.tokenUsage.totalTokens)} tokens
              </span>
            )}
            <span className={styles.metaText} title="Time taken by this step">
              {formatElapsed(step.durationSeconds)}
            </span>
            <span className={styles.metaText} title="Started at">
              {formatClockTime(step.startedAt)}
            </span>
            <Icon
              name="chevron-down"
              size="lg"
              className={joinClassNames(styles.chevron, isExpanded && styles.chevronOpen)}
            />
          </span>
        </button>

        {isExpanded && (
          <div id={bodyId} className={styles.body}>
            {step.error && (
              <div className={styles.error} role="alert">
                <strong>{step.error.code || "Step failed"}</strong>
                {step.error.message && <span>{step.error.message}</span>}
              </div>
            )}
            <Section title="Output" count={outputCount} isOpenByDefault>
              <AgentTexts
                texts={step.agentOutput}
                agentNames={step.agentNames}
                skipTexts={variableValues}
              />
              <VariableList
                variables={step.output}
                emptyMessage={
                  step.agentOutput.length > 0
                    ? ""
                    : "This step did not add or change any workflow data."
                }
              />
            </Section>
            {usageItems.length > 0 && (
              <Section title="Token usage" isOpenByDefault>
                <DefinitionList label="Token usage" columns={3} items={usageItems} />
                {step.tokenUsage && step.agentNames.length > 1 && (
                  <p className={styles.note}>
                    Combined for the {step.agentNames.length} agents that ran in this step.
                  </p>
                )}
              </Section>
            )}
            {isAgentStep && !step.tokenUsage && (
              <Section title="Token usage" isOpenByDefault>
                <p className={styles.note}>The backend did not report token usage for this step.</p>
              </Section>
            )}
            <Section
              title="Input · what the step received"
              count={step.agentInput.length + step.input.length}
            >
              <AgentTexts texts={step.agentInput} agentNames={step.agentNames} />
              <VariableList
                variables={step.input}
                emptyMessage={
                  step.agentInput.length > 0
                    ? ""
                    : "No workflow data was available when this step started."
                }
              />
            </Section>
            {step.tools.length > 0 && (
              <Section title="Tools" count={step.tools.length}>
                <ReferenceList references={step.tools} />
              </Section>
            )}
            {step.skills.length > 0 && (
              <Section title="Skills" count={step.skills.length}>
                <ReferenceList references={step.skills} />
              </Section>
            )}
            {step.toolCalls.length > 0 && (
              <Section title="Tool calls" count={step.toolCalls.length} isOpenByDefault>
                <ul className={styles.plainList}>
                  {step.toolCalls.map((call, callIndex) => (
                    // A tool can be called many times in a step, so position identifies the call.
                    <li key={`${call.toolId}-${callIndex}`} className={styles.listRow}>
                      <span className={styles.toolName}>{call.name || "Unknown tool"}</span>
                      <Badge tone={TOOL_STATUS_DISPLAY[call.status].tone}>
                        {TOOL_STATUS_DISPLAY[call.status].label}
                        {call.status === "failed" && call.error ? ` · ${call.error}` : ""}
                      </Badge>
                    </li>
                  ))}
                </ul>
              </Section>
            )}
            {step.artifacts.length > 0 && (
              <Section title="Files created" count={step.artifacts.length} isOpenByDefault>
                <ul className={styles.plainList}>
                  {step.artifacts.map((artifact) => (
                    <li key={artifact.artifactId || artifact.name} className={styles.listRow}>
                      <span className={styles.mono}>{artifact.name || "Unnamed file"}</span>
                      {artifact.contentType && (
                        <span className={styles.metaText}>{artifact.contentType}</span>
                      )}
                    </li>
                  ))}
                </ul>
              </Section>
            )}
            {step.otherFields.length > 0 && (
              <Section title="Other recorded fields" count={step.otherFields.length}>
                <VariableList
                  variables={step.otherFields.map(({ key, value }) => ({
                    key,
                    label: key,
                    value,
                    producedBy: null,
                  }))}
                  emptyMessage=""
                />
              </Section>
            )}
            <Section title="Journal events" count={step.events.length}>
              <JournalEventList events={step.events} />
            </Section>
          </div>
        )}
      </div>
    </li>
  );
}
