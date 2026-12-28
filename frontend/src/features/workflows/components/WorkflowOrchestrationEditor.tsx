import { Button } from "../../../components/Button";
import { Checkbox } from "../../../components/Checkbox";
import { FormField } from "../../../components/FormField";
import { IconButton } from "../../../components/IconButton";
import type { RichOption } from "../../../components/OptionSelect";
import { SearchableSelect } from "../../../components/SearchableSelect";
import { SelectInput } from "../../../components/SelectInput";
import { TextInput } from "../../../components/TextInput";
import { hasFeature } from "../api/workflowsApi";
import type { HandoffRoute, OrchestrationSettings, WorkflowType } from "../types";
import styles from "./WorkflowStepEditor.module.scss";

const RESPONSIBILITY_MAX_LENGTH = 2000;
const ROUTE_DESCRIPTION_MAX_LENGTH = 500;

interface WorkflowOrchestrationEditorProps {
  workflowType: WorkflowType;
  settings: OrchestrationSettings;
  onChange: (transform: (current: OrchestrationSettings) => OrchestrationSettings) => void;
  workflowTypeOptions: ReadonlyArray<{ value: string; label: string }>;
  onWorkflowTypeChange: (workflowTypeId: string) => void;
  agentOptions: readonly RichOption[];
  agentNamesById: ReadonlyMap<string, string>;
  isLoadingAgents: boolean;
  agentsErrorMessage: string | null;
}

function withAgent(options: readonly RichOption[], agentId: string): RichOption[] {
  return agentId && !options.some((option) => option.value === agentId)
    ? [{ value: agentId, label: agentId, description: "Not in this project" }, ...options]
    : [...options];
}

/**
 * The team of an orchestration workflow, edited from what its type declares: how many
 * participants it needs, its role agents (orchestrator,
 * manager…), its limits (each capped by a system limit), and, where the type has them, a start
 * agent and handoff routes. Nothing here knows a type by name.
 */
export function WorkflowOrchestrationEditor({
  workflowType,
  settings,
  onChange,
  workflowTypeOptions,
  onWorkflowTypeChange,
  agentOptions,
  agentNamesById,
  isLoadingAgents,
  agentsErrorMessage,
}: WorkflowOrchestrationEditorProps) {
  const participantIds = settings.participants.map((participant) => participant.agentId);
  const nameOf = (agentId: string) => agentNamesById.get(agentId) ?? (agentId || "No agent yet");
  const participantOptions = settings.participants
    .filter((participant) => participant.agentId)
    .map((participant) => ({ value: participant.agentId, label: nameOf(participant.agentId) }));
  const requirement = workflowType.participants;
  const participantHint = [
    requirement
      ? `At least ${requirement.min} participant${requirement.min === 1 ? "" : "s"}.`
      : "",
    agentsErrorMessage ? `Couldn't load agents: ${agentsErrorMessage}` : "",
  ]
    .filter(Boolean)
    .join(" ");

  function setParticipant(
    index: number,
    changes: Partial<OrchestrationSettings["participants"][number]>,
  ) {
    onChange((current) => ({
      ...current,
      participants: current.participants.map((participant, position) =>
        position === index ? { ...participant, ...changes } : participant,
      ),
    }));
  }

  function setRoute(index: number, changes: Partial<HandoffRoute>) {
    onChange((current) => ({
      ...current,
      handoffs: current.handoffs.map((route, position) =>
        position === index ? { ...route, ...changes } : route,
      ),
    }));
  }

  return (
    <aside className={styles.editor} aria-label="Edit agent team">
      <div className={styles.section}>
        <FormField label="Workflow type" helperText={workflowType.description}>
          {(controlProps) => (
            <SelectInput
              {...controlProps}
              options={workflowTypeOptions}
              value={workflowType.id}
              onValueChange={onWorkflowTypeChange}
            />
          )}
        </FormField>
      </div>

      <fieldset className={styles.section}>
        <legend className={styles.sectionTitle}>Participants</legend>
        {participantHint && <p className={styles.hint}>{participantHint}</p>}
        {settings.participants.map((participant, index) => (
          <div
            key={index}
            className={styles.parallelAgent}
            role="group"
            aria-label={`Participant ${index + 1}`}
          >
            <FormField label={`Participant ${index + 1}`}>
              {(controlProps) => (
                <SearchableSelect
                  {...controlProps}
                  options={withAgent(
                    agentOptions.filter(
                      (option) =>
                        option.value === participant.agentId ||
                        !participantIds.includes(option.value),
                    ),
                    participant.agentId,
                  )}
                  value={participant.agentId}
                  placeholder="Search agents"
                  emptyMessage={
                    isLoadingAgents ? "Loading agents…" : "No agents in this project yet."
                  }
                  onValueChange={(agentId) => setParticipant(index, { agentId })}
                />
              )}
            </FormField>
            {hasFeature(workflowType, "responsibilities") && (
              <FormField
                label={`Responsibility of participant ${index + 1}`}
                helperText="What this agent is for. Whoever coordinates the team reads it."
              >
                {(controlProps) => (
                  <TextInput
                    {...controlProps}
                    maxLength={RESPONSIBILITY_MAX_LENGTH}
                    value={participant.responsibility}
                    onChange={(event) =>
                      setParticipant(index, { responsibility: event.target.value })
                    }
                  />
                )}
              </FormField>
            )}
            <div className={styles.stepActions}>
              <IconButton
                icon="trash-danger"
                label={`Remove participant ${index + 1}`}
                onClick={() =>
                  onChange((current) => ({
                    ...current,
                    participants: current.participants.filter((_, position) => position !== index),
                  }))
                }
              />
            </div>
          </div>
        ))}
        <div className={styles.stepActions}>
          <Button
            size="sm"
            leadingIcon="plus"
            onClick={() =>
              onChange((current) => ({
                ...current,
                participants: [...current.participants, { agentId: "", responsibility: "" }],
              }))
            }
          >
            Add participant
          </Button>
        </div>
      </fieldset>

      {workflowType.roles.length > 0 && (
        <div className={styles.section}>
          {workflowType.roles.map((role) => (
            <FormField
              key={role.field}
              label={role.name}
              isRequired
              helperText={`${role.description} It can't be a participant too.`}
            >
              {(controlProps) => (
                <SearchableSelect
                  {...controlProps}
                  options={withAgent(
                    agentOptions.filter((option) => !participantIds.includes(option.value)),
                    settings.roles[role.field] ?? "",
                  )}
                  value={settings.roles[role.field] ?? ""}
                  placeholder="Search agents"
                  emptyMessage={
                    isLoadingAgents ? "Loading agents…" : "No agents in this project yet."
                  }
                  onValueChange={(agentId) =>
                    onChange((current) => ({
                      ...current,
                      roles: { ...current.roles, [role.field]: agentId },
                    }))
                  }
                />
              )}
            </FormField>
          ))}
        </div>
      )}

      {hasFeature(workflowType, "start_agent") && (
        <div className={styles.section}>
          <FormField
            label="Starts with"
            isRequired
            helperText="The participant that takes the request first."
          >
            {(controlProps) => (
              <SelectInput
                {...controlProps}
                options={[{ value: "", label: "Choose a participant" }, ...participantOptions]}
                value={settings.startAgentId}
                onValueChange={(startAgentId) =>
                  onChange((current) => ({ ...current, startAgentId }))
                }
              />
            )}
          </FormField>
        </div>
      )}

      {hasFeature(workflowType, "handoff_routes") && (
        <fieldset className={styles.section}>
          <legend className={styles.sectionTitle}>Handoff routes</legend>
          <p className={styles.hint}>
            {settings.handoffs.length === 0
              ? "No routes: every participant can hand off to every other one."
              : "Only these handoffs are allowed."}
          </p>
          {settings.handoffs.map((route, index) => (
            <div
              key={index}
              className={styles.parallelAgent}
              role="group"
              aria-label={`Route ${index + 1}`}
            >
              <FormField label={`Route ${index + 1} from`}>
                {(controlProps) => (
                  <SelectInput
                    {...controlProps}
                    options={[{ value: "", label: "Choose a participant" }, ...participantOptions]}
                    value={route.from}
                    onValueChange={(from) =>
                      setRoute(index, { from, to: route.to.filter((target) => target !== from) })
                    }
                  />
                )}
              </FormField>
              <div role="group" aria-label={`Route ${index + 1} may hand off to`}>
                {participantOptions
                  .filter((option) => option.value !== route.from)
                  .map((option) => (
                    <Checkbox
                      key={option.value}
                      label={option.label}
                      checked={route.to.includes(option.value)}
                      onCheckedChange={(isChecked) =>
                        setRoute(index, {
                          to: isChecked
                            ? [...route.to, option.value]
                            : route.to.filter((target) => target !== option.value),
                        })
                      }
                    />
                  ))}
              </div>
              <FormField
                label={`Route ${index + 1} description`}
                helperText="When to hand off this way."
              >
                {(controlProps) => (
                  <TextInput
                    {...controlProps}
                    maxLength={ROUTE_DESCRIPTION_MAX_LENGTH}
                    value={route.description}
                    onChange={(event) => setRoute(index, { description: event.target.value })}
                  />
                )}
              </FormField>
              <div className={styles.stepActions}>
                <IconButton
                  icon="trash-danger"
                  label={`Remove route ${index + 1}`}
                  onClick={() =>
                    onChange((current) => ({
                      ...current,
                      handoffs: current.handoffs.filter((_, position) => position !== index),
                    }))
                  }
                />
              </div>
            </div>
          ))}
          <div className={styles.stepActions}>
            <Button
              size="sm"
              leadingIcon="plus"
              onClick={() =>
                onChange((current) => ({
                  ...current,
                  handoffs: [...current.handoffs, { from: "", to: [], description: "" }],
                }))
              }
            >
              Add route
            </Button>
          </div>
        </fieldset>
      )}

      {workflowType.limits.length > 0 && (
        <div className={styles.section}>
          {workflowType.limits.map((limit) => (
            <FormField
              key={limit.field}
              label={limit.name}
              isRequired={limit.required}
              helperText={`${limit.description} ${
                limit.max === null
                  ? "The system limit for this is not configured yet."
                  : `From ${limit.min} to ${limit.max}.`
              }`}
            >
              {(controlProps) => (
                <TextInput
                  {...controlProps}
                  inputMode="numeric"
                  value={settings.limits[limit.field] ?? ""}
                  onChange={(event) =>
                    onChange((current) => ({
                      ...current,
                      limits: { ...current.limits, [limit.field]: event.target.value },
                    }))
                  }
                />
              )}
            </FormField>
          ))}
        </div>
      )}
    </aside>
  );
}
