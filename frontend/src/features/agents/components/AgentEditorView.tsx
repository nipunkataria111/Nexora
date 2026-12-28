import type { FormEvent } from "react";
import { Button } from "../../../components/Button";
import { Checkbox } from "../../../components/Checkbox";
import { FormField } from "../../../components/FormField";
import { OptionSelect } from "../../../components/OptionSelect";
import { StatusMessage } from "../../../components/StatusMessage";
import { TextArea } from "../../../components/TextArea";
import { TextInput } from "../../../components/TextInput";
import { PageHeader, type BreadcrumbItem } from "../../../layouts/AppShell/PageHeader";
import { buildAgentDetailPath } from "../agentRoutes";
import { AGENT_NAME_MAX_LENGTH } from "../hooks/agentFormValidation";
import { useAgentEditor } from "../hooks/useAgentEditor";
import { AgentModelSelection } from "./AgentModelSelection";
import { AgentRuntimeSection } from "./AgentRuntimeSection";
import { AgentSkillPreview } from "./AgentSkillPreview";
import { AgentToolPicker } from "./AgentToolPicker";
import styles from "./AgentEditorView.module.scss";

interface AgentEditorViewProps {
  /** null to create a new agent. */
  agentId: string | null;
  parentBreadcrumbTrail: readonly BreadcrumbItem[];
}

export function AgentEditorView({ agentId, parentBreadcrumbTrail }: AgentEditorViewProps) {
  const {
    isEditing,
    existingAgent,
    isLoading,
    formValues,
    fieldErrors,
    llmOptions,
    skillOptions,
    skillSelectValue,
    chooseSkill,
    projectTools,
    toolsLoadFailed,
    toggleTool,
    modelOptions,
    modelsEmptyMessage,
    chooseProvider,
    chooseModel,
    reloadModels,
    haveModelsFailed,
    selectedConfiguration,
    modelContext,
    systemLimits,
    modelWarnings,
    hasLlmLoadFailed,
    hasSkillLoadFailed,
    selectedSkill,
    skillCopy,
    isUsingAgentCopy,
    requiresApproval,
    canSetApproval,
    savingMode,
    updateField,
    setRequiresApproval,
    submit,
    cancel,
    openSkillEditor,
  } = useAgentEditor(agentId);

  const pageTitle = isEditing ? "Edit agent" : "Create agent";
  const breadcrumbTrail: BreadcrumbItem[] =
    isEditing && existingAgent && agentId
      ? [
          ...parentBreadcrumbTrail,
          { label: existingAgent.name, to: buildAgentDetailPath(agentId) },
          pageTitle,
        ]
      : [...parentBreadcrumbTrail, pageTitle];

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    submit("create");
  }

  return (
    <>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title={pageTitle}
        description="Name the agent and choose its skill, then configure the model it runs on and its limits."
      />

      {isLoading || !formValues ? (
        <div className={styles.loadingCard}>
          <StatusMessage tone="loading" message="Loading…" />
        </div>
      ) : (
        <form className={styles.form} onSubmit={handleSubmit} noValidate>
          <section className={styles.formCard} aria-label="Agent details">
            <FormField
              label="Agent Name"
              isRequired
              helperText="Used as the agent identifier. Must be unique."
              errorMessage={fieldErrors.name}
            >
              {(controlProps) => (
                <TextInput
                  {...controlProps}
                  placeholder="e.g. Release Notes Agent"
                  value={formValues.name}
                  maxLength={AGENT_NAME_MAX_LENGTH}
                  onChange={(event) => updateField("name", event.target.value)}
                />
              )}
            </FormField>
            <FormField
              label="Skill"
              isRequired
              helperText="Skills from the Skill Library."
              errorMessage={fieldErrors.skillId}
            >
              {(controlProps) => (
                <OptionSelect
                  {...controlProps}
                  options={skillOptions}
                  value={skillSelectValue}
                  placeholder="Select a skill"
                  emptyMessage={
                    hasSkillLoadFailed
                      ? "Couldn't load skills. Refresh to try again."
                      : "No skills in the Skill Library yet."
                  }
                  onValueChange={chooseSkill}
                />
              )}
            </FormField>
            <Checkbox
              className={styles.fullWidth}
              label="Requires approval"
              description={
                canSetApproval
                  ? "A run pauses before each call to this agent's mapped tools until someone with approval rights approves or rejects it. Saved on the tools, so it applies to every agent that uses them."
                  : "Map a REST tool first: approval is saved on those tools. Integration tools keep the policy set when they were reviewed."
              }
              checked={requiresApproval}
              disabled={!canSetApproval}
              onCheckedChange={setRequiresApproval}
            />
            <div className={styles.fullWidth}>
              <AgentToolPicker
                tools={projectTools}
                selectedIds={formValues.toolIds}
                hasLoadFailed={toolsLoadFailed}
                onToggle={toggleTool}
              />
            </div>
            <FormField
              label="Description"
              helperText="Optional."
              className={styles.fullWidth}
              errorMessage={fieldErrors.description}
            >
              {(controlProps) => (
                <TextArea
                  {...controlProps}
                  placeholder="What this agent is responsible for"
                  value={formValues.description}
                  onChange={(event) => updateField("description", event.target.value)}
                />
              )}
            </FormField>
            <FormField
              label="Instructions"
              helperText="Optional. How the agent should behave: its role, tone and rules."
              className={styles.fullWidth}
              errorMessage={fieldErrors.instructions}
            >
              {(controlProps) => (
                <TextArea
                  {...controlProps}
                  placeholder="You are a business analyst. Extract requirements, gaps and risks…"
                  value={formValues.instructions}
                  onChange={(event) => updateField("instructions", event.target.value)}
                />
              )}
            </FormField>
          </section>

          <AgentRuntimeSection
            formValues={formValues}
            fieldErrors={fieldErrors}
            modelContext={modelContext}
            requiresContextBudget={Boolean(selectedConfiguration?.requiresContextBudget)}
            systemLimits={systemLimits}
            onChange={updateField}
          >
            <AgentModelSelection
              configurationId={formValues.llmConfigurationId}
              modelId={formValues.modelName}
              providerOptions={llmOptions}
              modelOptions={modelOptions}
              hasProviderLoadFailed={hasLlmLoadFailed}
              modelsEmptyMessage={modelsEmptyMessage}
              haveModelsFailed={haveModelsFailed}
              capacityProblem={modelContext.status === "unavailable" ? modelContext.message : ""}
              warnings={modelWarnings}
              errors={fieldErrors}
              onProviderChange={chooseProvider}
              onModelChange={chooseModel}
              onRetry={reloadModels}
            />
          </AgentRuntimeSection>

          <AgentSkillPreview
            skill={selectedSkill}
            skillCopy={skillCopy}
            isAgentCopy={isUsingAgentCopy}
            onEditForAgent={openSkillEditor}
          />

          <div className={styles.actions}>
            <Button variant="ghost" onClick={cancel} disabled={savingMode !== null}>
              Cancel
            </Button>
            <div className={styles.primaryActions}>
              <Button
                leadingIcon="save"
                onClick={() => submit("draft")}
                isLoading={savingMode === "draft"}
                disabled={savingMode === "create"}
              >
                Save as Draft
              </Button>
              <Button
                type="submit"
                variant="primary"
                leadingIcon="rocket"
                isLoading={savingMode === "create"}
                disabled={savingMode === "draft"}
              >
                {isEditing ? "Save Agent" : "Create Agent"}
              </Button>
            </div>
          </div>
        </form>
      )}
    </>
  );
}
