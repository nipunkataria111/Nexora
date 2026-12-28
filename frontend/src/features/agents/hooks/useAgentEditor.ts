import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router";
import type { SerializedAppError } from "../../../errors";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import {
  loadSkillDetail,
  loadSkills,
  selectSkillDetail,
  selectSkillListStatus,
  selectSkillSummaries,
} from "../../skills";
import { useSystemLimits } from "../../systemLimits";
import {
  fetchAgentDefaults,
  fetchAgentLlmOptions,
  type AgentDefaults,
  type AgentLlmOption,
} from "../api/agentsApi";
import {
  buildAgentDetailPath,
  buildAgentSkillEditorPath,
  NEW_AGENT_DRAFT_KEY,
} from "../agentRoutes";
import {
  editorDraftApprovalChanged,
  editorDraftCleared,
  editorDraftFieldChanged,
  editorDraftSkillChosen,
  editorDraftStarted,
  loadAgentDetail,
  loadAgents,
  saveAgent,
  selectAgentDetail,
  selectAgentEditorDraft,
  selectAgentListStatus,
  selectAgentSummaries,
} from "../store/agentsSlice";
import type { AgentDetail, AgentFormField, AgentFormValues, AgentSaveMode } from "../types";
import { validateAgentForm, type AgentFieldErrors } from "./agentFormValidation";
import { validateAgentLimits } from "./agentLimitsValidation";
import { useProjectReadyEffect, useProjectScope } from "../../projects";
import { useLlmModels, useModelContext } from "./useLlmModels";
import { validateAgentRuntime } from "./agentRuntimeValidation";
import { useSavedSkillCopy } from "./useSavedSkillCopy";
import {
  isAgentSkillCopyId,
  readAgentCopyOptionValue,
  toAgentCopyOptionValue,
  toFormSkillId,
} from "../agentSkillReferences";
import { fetchTools, type ToolSummary } from "../../tools";
import { editorDraftToolsChanged } from "../store/agentsSlice";

/** Router state set when returning from the skill editor, so the draft is resumed, not reset. */
export interface AgentEditorLocationState {
  isReturningFromSkillEditor?: boolean;
}

function readTopP(options: Record<string, unknown> | undefined): string {
  const topP = options?.top_p;
  return typeof topP === "number" ? String(topP) : "";
}

function buildInitialFormValues(existingAgent: AgentDetail | null): AgentFormValues {
  return {
    name: existingAgent?.name ?? "",
    description: existingAgent?.description ?? "",
    llmConfigurationId: existingAgent?.llmConfigurationId ?? "",
    modelName: existingAgent?.modelName ?? "",
    // The form picks Skill Library skills, so an agent's own copy shows as its original.
    skillId: existingAgent?.skills[0] ? toFormSkillId(existingAgent.skills[0]) : "",
    instructions: existingAgent?.backendSettings.instructions ?? "",
    maxTokens: existingAgent?.backendSettings.maxTokens?.toString() ?? "",
    maxRunTokens: existingAgent?.backendSettings.maxRunTokens?.toString() ?? "",
    maxRunCost: existingAgent?.backendSettings.maxCost?.toString() ?? "",
    maxTurns: existingAgent?.backendSettings.maxTurns?.toString() ?? "",
    maxToolCalls: existingAgent?.backendSettings.maxToolCalls?.toString() ?? "",
    contextTokens: existingAgent?.backendSettings.contextTokens?.toString() ?? "",
    temperature: existingAgent?.backendSettings.temperature?.toString() ?? "",
    topP: readTopP(existingAgent?.backendSettings.generationOptions),
    toolIds: existingAgent?.toolIds ?? [],
  };
}

const AGENT_FORM_FIELDS: readonly AgentFormField[] = [
  "name",
  "description",
  "llmConfigurationId",
  "modelName",
  "skillId",
  "instructions",
  "maxTokens",
  "maxRunTokens",
  "maxRunCost",
  "maxTurns",
  "maxToolCalls",
  "contextTokens",
  "temperature",
  "topP",
];

function pickAgentFieldErrors(fieldErrors: Record<string, string> | undefined): AgentFieldErrors {
  const agentFieldErrors: AgentFieldErrors = {};
  Object.entries(fieldErrors ?? {}).forEach(([fieldName, fieldMessage]) => {
    const matchingField = AGENT_FORM_FIELDS.find((formField) => formField === fieldName);
    if (matchingField) agentFieldErrors[matchingField] = fieldMessage;
  });
  return agentFieldErrors;
}

/** Drives the create/edit agent page. `agentId` is null when creating. */
export function useAgentEditor(agentId: string | null) {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const location = useLocation();
  const draftKey = agentId ?? NEW_AGENT_DRAFT_KEY;
  const isReturningFromSkillEditor = Boolean(
    (location.state as AgentEditorLocationState | null)?.isReturningFromSkillEditor,
  );

  const draft = useAppSelector(selectAgentEditorDraft);
  const existingAgent = useAppSelector((state) =>
    agentId ? selectAgentDetail(state, agentId) : null,
  );
  const agents = useAppSelector(selectAgentSummaries);
  const agentListStatus = useAppSelector(selectAgentListStatus);
  const [llmConfigurations, setLlmConfigurations] = useState<AgentLlmOption[]>([]);
  const [hasLlmLoadFailed, setHasLlmLoadFailed] = useState(false);
  const skills = useAppSelector(selectSkillSummaries);
  const skillListStatus = useAppSelector(selectSkillListStatus);
  const [fieldErrors, setFieldErrors] = useState<AgentFieldErrors>({});
  const [savingMode, setSavingMode] = useState<AgentSaveMode | null>(null);
  const [projectTools, setProjectTools] = useState<ToolSummary[]>([]);
  const [toolsLoadFailed, setToolsLoadFailed] = useState(false);
  const { projectId } = useProjectScope();
  // What the administrator allows: shown next to each limit, and a higher value is caught before saving.
  const { state: systemLimitsState } = useSystemLimits();
  const systemLimits = systemLimitsState.status === "ready" ? systemLimitsState.limits : null;

  // Load everything the form needs, once the active project is known.
  const { isResolving: isProjectResolving } = useProjectScope();
  const loadAgent = useCallback(() => {
    if (agentId) void dispatch(loadAgentDetail(agentId));
  }, [agentId, dispatch]);
  useProjectReadyEffect(loadAgent);
  useEffect(() => {
    let active = true;
    if (!projectId) return;
    void fetchTools(projectId).then(
      (tools) => {
        if (active) {
          setProjectTools(tools);
          setToolsLoadFailed(false);
        }
      },
      () => {
        if (active) setToolsLoadFailed(true);
      },
    );
    return () => {
      active = false;
    };
  }, [projectId]);
  useEffect(() => {
    if (!isProjectResolving && agentListStatus === "idle") void dispatch(loadAgents());
  }, [agentListStatus, dispatch, isProjectResolving]);
  // Configurations come from the project-scoped, secret-free catalogue (agent:read), not the admin API.
  useEffect(() => {
    let active = true;
    if (!projectId) return;
    fetchAgentLlmOptions(projectId).then(
      (options) => {
        if (!active) return;
        setLlmConfigurations(options);
        setHasLlmLoadFailed(false);
      },
      () => active && setHasLlmLoadFailed(true),
    );
    return () => {
      active = false;
    };
  }, [projectId]);
  // The Skill Library is global, so skills don't wait for the active project.
  useEffect(() => {
    if (skillListStatus === "idle") void dispatch(loadSkills());
  }, [dispatch, skillListStatus]);

  // Start a fresh draft unless we are coming back from the skill editor for the same agent.
  const isAgentReady = agentId === null || existingAgent !== null;
  const shouldStartDraft =
    isAgentReady && (draft?.draftKey !== draftKey || !isReturningFromSkillEditor);
  const [hasStartedDraft, setHasStartedDraft] = useState(false);
  useEffect(() => {
    if (hasStartedDraft || !isAgentReady) return;
    if (shouldStartDraft) {
      dispatch(
        editorDraftStarted({
          draftKey,
          formValues: buildInitialFormValues(existingAgent),
          skillCopy: existingAgent?.skillCopy ?? null,
          requiresApproval: null,
        }),
      );
    }
    setHasStartedDraft(true);
  }, [dispatch, draftKey, existingAgent, hasStartedDraft, isAgentReady, shouldStartDraft]);

  // A draft cleared while the editor stays mounted (leaving and coming straight back before the
  // page in between rendered) is started again rather than left loading.
  useEffect(() => {
    if (hasStartedDraft && !draft) setHasStartedDraft(false);
  }, [draft, hasStartedDraft]);

  const activeDraft = hasStartedDraft && draft?.draftKey === draftKey ? draft : null;
  const formValues = activeDraft?.formValues ?? null;
  const selectedSkillId = formValues?.skillId ?? "";

  // An agent copy whose original isn't known is chosen by its own id, which isn't in the library.
  const isCopyChosen = isAgentSkillCopyId(existingAgent?.skills ?? [], selectedSkillId);
  const librarySkillId = isCopyChosen ? "" : selectedSkillId;
  const selectedSkill = useAppSelector((state) =>
    librarySkillId ? selectSkillDetail(state, librarySkillId) : null,
  );
  // The preview needs the SKILL.md, which only the detail has; a loaded skill isn't re-fetched.
  const hasSelectedSkill = selectedSkill !== null;
  useEffect(() => {
    if (librarySkillId && !hasSelectedSkill) void dispatch(loadSkillDetail(librarySkillId));
  }, [dispatch, hasSelectedSkill, librarySkillId]);
  // An agent that saved its own copy of the chosen skill shows and edits that copy, unless the
  // Skill Library's version was chosen instead (saving then replaces the copy with it).
  const { savedCopy: savedSkillCopy } = useSavedSkillCopy(agentId, selectedSkillId);
  const useLibrarySkill = Boolean(activeDraft?.useLibrarySkill);
  const shownSkillCopy = useLibrarySkill ? null : savedSkillCopy;
  const offersLibraryVersion = savedSkillCopy !== null && !isCopyChosen;
  // Approval is a tool setting: the box shows whether every tool the agent is saved with needs it.
  // Integration tools keep the policy set when they were reviewed, so the box leaves them alone.
  const approvableTools = useMemo(
    () => projectTools.filter((tool) => !tool.integration && formValues?.toolIds.includes(tool.id)),
    [formValues?.toolIds, projectTools],
  );
  const savedToolIds = existingAgent?.toolIds;
  const toolsRequireApproval = useMemo(() => {
    const savedTools = projectTools.filter(
      (tool) => !tool.integration && savedToolIds?.includes(tool.id),
    );
    return savedTools.length > 0 && savedTools.every((tool) => tool.requiresApproval);
  }, [projectTools, savedToolIds]);
  const requiresApproval = activeDraft?.requiresApproval ?? toolsRequireApproval;
  // Ticked: every mapped tool without it gets it (a newly mapped one too). Unticked by the user:
  // the mapped tools that have it lose it. An untouched box costs no request.
  const approvalToolsToSave = requiresApproval
    ? approvableTools.filter((tool) => !tool.requiresApproval)
    : activeDraft?.requiresApproval === false
      ? approvableTools.filter((tool) => tool.requiresApproval)
      : [];

  const llmOptions = useMemo(
    () =>
      llmConfigurations.map((configuration) => ({
        value: configuration.id,
        label: configuration.name || configuration.providerName,
        description: [configuration.providerName, configuration.endpointHost]
          .filter(Boolean)
          .join(" · "),
      })),
    [llmConfigurations],
  );
  const selectedConfiguration =
    llmConfigurations.find((option) => option.id === formValues?.llmConfigurationId) ?? null;
  const currentConfigurationId = formValues?.llmConfigurationId ?? "";
  const currentModelId = formValues?.modelName ?? "";
  const { modelsState, reloadModels } = useLlmModels(projectId, currentConfigurationId);
  const modelContext = useModelContext(projectId, currentConfigurationId, currentModelId);
  const capacity = modelContext.status === "ready" ? modelContext.contextTokens : null;
  const catalogue = useMemo(
    () => (modelsState.status === "succeeded" ? modelsState.models : []),
    [modelsState],
  );
  const savedModelId =
    existingAgent && existingAgent.llmConfigurationId === currentConfigurationId
      ? existingAgent.modelName
      : "";
  const modelOptions = useMemo(() => {
    const options = catalogue.map((model) => ({
      value: model.id,
      label: model.name,
      description: [
        model.name !== model.id ? model.id : "",
        model.contextTokens ? `${model.contextTokens.toLocaleString("en-US")} ctx` : "",
      ]
        .filter(Boolean)
        .join(" · "),
    }));
    // An agent's saved model stays selectable even if the provider no longer lists it.
    const isListed = catalogue.some((model) => model.id === savedModelId);
    return savedModelId && !isListed && modelsState.status !== "loading"
      ? [
          { value: savedModelId, label: savedModelId, description: "Current model · not listed" },
          ...options,
        ]
      : options;
  }, [catalogue, modelsState.status, savedModelId]);
  const modelsEmptyMessage =
    modelsState.status === "loading"
      ? "Discovering models…"
      : modelsState.status === "failed"
        ? `Couldn't load models: ${modelsState.message}`
        : "This connection offers no models.";

  // New agents start with the backend's default limits, shown in the fields that are still blank.
  const [defaults, setDefaults] = useState<AgentDefaults | null>(null);
  useEffect(() => {
    let active = true;
    if (!projectId || agentId) return;
    // Without them the fields stay blank and the backend applies the same defaults on save.
    void fetchAgentDefaults(projectId).then(
      (loaded) => active && setDefaults(loaded),
      () => undefined,
    );
    return () => {
      active = false;
    };
  }, [agentId, projectId]);
  const hasAppliedDefaults = useRef(false);
  const suggestedOutput = useRef("");
  const hasDraft = Boolean(formValues);
  useEffect(() => {
    if (!defaults || !formValues || hasAppliedDefaults.current) return;
    hasAppliedDefaults.current = true;
    const values: Array<[AgentFormField, number | null]> = [
      ["maxTokens", defaults.maxOutputTokens],
      ["maxRunTokens", defaults.maxTokens],
      ["maxRunCost", defaults.maxCost],
      ["maxTurns", defaults.maxTurns],
      ["maxToolCalls", defaults.maxToolCalls],
      ["temperature", defaults.temperature],
    ];
    values.forEach(([field, value]) => {
      if (value !== null && formValues[field] === "") {
        dispatch(editorDraftFieldChanged({ field, value: String(value) }));
      }
    });
    suggestedOutput.current = String(defaults.maxOutputTokens ?? "");
    // Once, when both the defaults and the draft are there.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [defaults, hasDraft]);

  // A newly chosen model brings its capacity as the budget (and an output default that fits it).
  const modelAwaitingBudget = useRef("");
  useEffect(() => {
    if (modelContext.status !== "ready" || !formValues) return;
    if (modelAwaitingBudget.current !== modelContext.modelId) return;
    modelAwaitingBudget.current = "";
    if (formValues.contextTokens === "") {
      dispatch(
        editorDraftFieldChanged({
          field: "contextTokens",
          value: String(modelContext.contextTokens),
        }),
      );
    }
    const output = String(modelContext.maxOutputTokens ?? "");
    if (output && formValues.maxTokens === suggestedOutput.current) {
      dispatch(editorDraftFieldChanged({ field: "maxTokens", value: output }));
      suggestedOutput.current = output;
    }
    // Only when a discovery finishes; later edits are the user's.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modelContext]);

  const runtimeErrors = useMemo(
    () =>
      validateAgentRuntime(
        formValues ?? { contextTokens: "", maxTokens: "", temperature: "", topP: "" },
        capacity,
      ),
    [capacity, formValues],
  );
  const limitErrors = useMemo(
    () => validateAgentLimits(formValues, systemLimits),
    [formValues, systemLimits],
  );
  const skillOptions = useMemo(() => {
    const libraryOptions =
      // Inactive skills aren't offered, unless the agent already uses one.
      skills
        .filter((skill) => skill.status !== "inactive" || skill.id === selectedSkillId)
        .flatMap((skill) => {
          const libraryOption = {
            value: skill.id,
            label: skill.name,
            description: [skill.version, skill.description].filter(Boolean).join(" · "),
          };
          if (!offersLibraryVersion || !savedSkillCopy || skill.id !== selectedSkillId) {
            return [libraryOption];
          }
          // The agent's own copy, and the library's version to replace it with.
          return [
            {
              value: toAgentCopyOptionValue(skill.id),
              label: savedSkillCopy.name || skill.name,
              description: [
                "Agent-specific copy",
                savedSkillCopy.version,
                savedSkillCopy.description,
              ]
                .filter(Boolean)
                .join(" · "),
            },
            {
              ...libraryOption,
              description: ["Skill Library", libraryOption.description].filter(Boolean).join(" · "),
            },
          ];
        });
    if (!isCopyChosen) return libraryOptions;
    // The agent's copy, when its original isn't known, is offered under its own id.
    const copyName =
      savedSkillCopy?.name ||
      existingAgent?.skills.find((skill) => skill.id === selectedSkillId)?.name ||
      "This agent's skill";
    return [
      {
        value: selectedSkillId,
        label: copyName,
        description: ["Agent-specific copy", savedSkillCopy?.version, savedSkillCopy?.description]
          .filter(Boolean)
          .join(" · "),
      },
      ...libraryOptions,
    ];
  }, [existingAgent, isCopyChosen, offersLibraryVersion, savedSkillCopy, selectedSkillId, skills]);
  const skillSelectValue =
    offersLibraryVersion && !useLibrarySkill
      ? toAgentCopyOptionValue(selectedSkillId)
      : selectedSkillId;
  const otherAgentNames = useMemo(
    () => agents.filter((agent) => agent.id !== agentId).map((agent) => agent.name),
    [agentId, agents],
  );

  function updateField(field: AgentFormField, value: string) {
    dispatch(editorDraftFieldChanged({ field, value }));
    setFieldErrors((previousErrors) => ({ ...previousErrors, [field]: undefined }));
  }

  /** The budget belongs to the model: choosing another one discards it. */
  function chooseProvider(configurationId: string) {
    if (configurationId === formValues?.llmConfigurationId) return;
    updateField("contextTokens", "");
    updateField("llmConfigurationId", configurationId);
  }

  function chooseModel(modelId: string) {
    if (modelId === formValues?.modelName) return;
    modelAwaitingBudget.current = modelId;
    updateField("contextTokens", "");
    updateField("modelName", modelId);
  }

  /**
   * Choosing the agent's own copy keeps it. Choosing a Skill Library skill means its current
   * version: saving the agent writes the library's files to the agent's copy, even when the agent
   * had a copy of that skill already (with or without knowing which original it came from).
   */
  function chooseSkill(optionValue: string) {
    const copySkillId = readAgentCopyOptionValue(optionValue);
    const isOwnCopy =
      copySkillId !== null || isAgentSkillCopyId(existingAgent?.skills ?? [], optionValue);
    dispatch(
      editorDraftSkillChosen({ skillId: copySkillId ?? optionValue, useLibrarySkill: !isOwnCopy }),
    );
    setFieldErrors((previousErrors) => ({ ...previousErrors, skillId: undefined }));
  }

  function toggleTool(toolId: string, checked: boolean) {
    const selected = formValues?.toolIds ?? [];
    dispatch(
      editorDraftToolsChanged(
        checked ? [...new Set([...selected, toolId])] : selected.filter((id) => id !== toolId),
      ),
    );
  }

  function leaveEditor(destination: string) {
    dispatch(editorDraftCleared());
    navigate(destination);
  }

  async function submit(saveMode: AgentSaveMode) {
    if (!activeDraft) return;
    const validationErrors = {
      ...validateAgentForm(activeDraft.formValues, { saveMode, existingNames: otherAgentNames }),
      // The system's and the model's limits apply to drafts too: the backend validates both the same way.
      ...limitErrors,
      ...runtimeErrors,
    };
    if (
      saveMode !== "draft" &&
      modelContext.status === "unavailable" &&
      activeDraft.formValues.contextTokens === ""
    ) {
      validationErrors.contextTokens =
        "Set a context budget: the model's capacity couldn't be discovered.";
    }
    setFieldErrors(validationErrors);
    if (Object.keys(validationErrors).length > 0) return;
    setSavingMode(saveMode);
    try {
      const savedAgent = await dispatch(
        saveAgent({
          agentId,
          formValues: activeDraft.formValues,
          saveMode,
          skillCopy: activeDraft.skillCopy,
          useLibrarySkill,
          toolApproval:
            approvalToolsToSave.length > 0
              ? { requiresApproval, tools: approvalToolsToSave }
              : null,
        }),
      ).unwrap();
      const successMessage =
        saveMode === "draft"
          ? `${savedAgent.name} saved as draft.`
          : agentId
            ? `${savedAgent.name} updated.`
            : `${savedAgent.name} created.`;
      dispatch(toastShown(successMessage, "success"));
      leaveEditor(buildAgentDetailPath(savedAgent.id));
    } catch (rejection) {
      const saveError = rejection as SerializedAppError;
      if (saveError.code === "VALIDATION_ERROR") {
        setFieldErrors(pickAgentFieldErrors(saveError.fieldErrors));
      }
      if (saveError.code !== "UNAUTHORIZED") dispatch(toastShown(saveError.message, "error"));
      setSavingMode(null);
    }
  }

  return {
    isEditing: agentId !== null,
    existingAgent,
    isLoading: !formValues,
    formValues,
    // Live checks against the selected model; save-time errors (e.g. from the backend) are kept too.
    fieldErrors: {
      ...limitErrors,
      ...runtimeErrors,
      ...Object.fromEntries(Object.entries(fieldErrors).filter(([, message]) => message)),
    } as AgentFieldErrors,
    llmOptions,
    selectedConfiguration,
    modelContext,
    systemLimits,
    modelWarnings: existingAgent?.runtimeWarnings ?? [],
    haveModelsFailed: modelsState.status === "failed",
    reloadModels,
    chooseProvider,
    chooseModel,
    skillOptions,
    projectTools,
    toolsLoadFailed,
    toggleTool,
    modelOptions,
    modelsEmptyMessage,
    hasLlmLoadFailed,
    hasSkillLoadFailed: skillListStatus === "failed",
    selectedSkill: shownSkillCopy ?? selectedSkill,
    skillCopy: activeDraft?.skillCopy ?? null,
    isUsingAgentCopy: Boolean(activeDraft?.skillCopy ?? shownSkillCopy),
    skillSelectValue,
    chooseSkill,
    requiresApproval,
    /** Approval is set on the mapped REST tools, so it needs at least one (and the tools loaded). */
    canSetApproval: approvableTools.length > 0,
    savingMode,
    updateField,
    setRequiresApproval: (isRequired: boolean) => dispatch(editorDraftApprovalChanged(isRequired)),
    submit: (saveMode: AgentSaveMode) => void submit(saveMode),
    cancel: () => leaveEditor(agentId ? buildAgentDetailPath(agentId) : ROUTE_PATHS.agents),
    openSkillEditor: () => navigate(buildAgentSkillEditorPath(agentId)),
  };
}
