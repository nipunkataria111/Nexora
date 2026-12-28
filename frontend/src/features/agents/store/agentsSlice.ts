import { createAsyncThunk, createSlice, type PayloadAction } from "@reduxjs/toolkit";
import type { SerializedAppError } from "../../../errors";
import type { RootState } from "../../../store/store";
import {
  toRejectedValue,
  type RequestStatus,
  type ThunkConfig,
  unlessRecentlyReceived,
} from "../../../store/thunkHelpers";
import { activeProjectChanged, requireActiveProjectId } from "../../projects";
import { notSupported } from "../../../api/backendLimits";
import type { SkillDetail } from "../../skills";
import { saveToolApproval, type ToolSummary } from "../../tools";
import {
  createAgent,
  deleteAgent,
  fetchAgentDetail,
  fetchAgentSkill,
  fetchAgentSkills,
  fetchAgents,
  updateAgent,
  updateAgentSkillPreload,
  updateAgentStatus,
} from "../api/agentsApi";
import type {
  AgentDetail,
  AgentFormValues,
  AgentSaveMode,
  AgentSkillCopy,
  AgentStatus,
  AgentSummary,
} from "../types";

/**
 * In-progress create/edit form. Lives in Redux (not component state) because the user
 * leaves the form to edit an agent-specific skill copy and must come back to it intact.
 */
export interface AgentEditorDraft {
  /** "new" for the create flow, otherwise the id of the agent being edited. */
  draftKey: string;
  formValues: AgentFormValues;
  skillCopy: AgentSkillCopy | null;
  /** The "Requires approval" box once changed; null while it shows the mapped tools' setting. */
  requiresApproval: boolean | null;
  /**
   * The Skill Library's current version of the skill was chosen over the agent's own copy:
   * saving replaces the copy's files with the library's.
   */
  useLibrarySkill?: boolean;
}

interface AgentsState {
  summaries: AgentSummary[];
  listStatus: RequestStatus;
  listError: SerializedAppError | null;
  detailsById: Record<string, AgentDetail>;
  detailStatusById: Record<string, RequestStatus>;
  detailErrorById: Record<string, SerializedAppError>;
  editorDraft: AgentEditorDraft | null;
  /** Agents' own skill copies as last read, by `agentSkillCopyKey`. */
  skillCopiesByKey: Record<string, SkillDetail>;
}

const initialState: AgentsState = {
  summaries: [],
  listStatus: "idle",
  listError: null,
  detailsById: {},
  detailStatusById: {},
  detailErrorById: {},
  editorDraft: null,
  skillCopiesByKey: {},
};

function agentSkillCopyKey(agentId: string, skillId: string): string {
  return `${agentId}/${skillId}`;
}

export const loadAgents = createAsyncThunk<AgentSummary[], void, ThunkConfig>(
  "agents/loadList",
  async (_, { getState, rejectWithValue }) => {
    try {
      return await fetchAgents(requireActiveProjectId(getState() as RootState));
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "agents/loadList"));
    }
  },
);

export const loadAgentDetail = createAsyncThunk<AgentDetail, string, ThunkConfig>(
  "agents/loadDetail",
  async (agentId, { getState, rejectWithValue }) => {
    try {
      return await fetchAgentDetail(requireActiveProjectId(getState() as RootState), agentId);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "agents/loadDetail"));
    }
  },
  { condition: unlessRecentlyReceived("agents", (state, id) => selectAgentDetail(state, id)) },
);

/** The skills as one agent uses them. Not cached: only the agent skill view reads them. */
export const loadAgentSkills = createAsyncThunk<SkillDetail[], string, ThunkConfig>(
  "agents/loadSkills",
  async (agentId, { getState, rejectWithValue }) => {
    try {
      return await fetchAgentSkills(requireActiveProjectId(getState() as RootState), agentId);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "agents/loadSkills"));
    }
  },
);

/**
 * An agent's own copy of a skill (`GET …/agents/{agentId}/skills/{skillId}`, by the copy's id),
 * which the editor shows and edits instead of the Skill Library original.
 */
export const loadAgentSkillCopy = createAsyncThunk<
  SkillDetail,
  { agentId: string; skillId: string },
  ThunkConfig
>("agents/loadSkillCopy", async ({ agentId, skillId }, { getState, rejectWithValue }) => {
  try {
    return await fetchAgentSkill(requireActiveProjectId(getState() as RootState), agentId, skillId);
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "agents/loadSkillCopy"));
  }
});

interface SaveAgentArgs {
  agentId: string | null;
  formValues: AgentFormValues;
  saveMode: AgentSaveMode;
  /** The draft's edited copy of the chosen skill; the backend can't store one (see below). */
  skillCopy: AgentSkillCopy | null;
  /**
   * "Requires approval" to save on the agent's mapped tools: only the tools whose setting differs
   * are listed (approval lives on tools). Null when nothing changes.
   */
  toolApproval: { requiresApproval: boolean; tools: readonly ToolSummary[] } | null;
  /** Replace the agent's copy with the Skill Library's current version of the skill. */
  useLibrarySkill?: boolean;
}

/** Save as Draft → Draft. Otherwise Active, except a paused agent stays paused when edited. */
function statusForSave(saveMode: AgentSaveMode, existingAgent: AgentDetail | null): AgentStatus {
  if (saveMode === "draft") return "draft";
  return existingAgent?.status === "paused" ? "paused" : "active";
}

export const saveAgent = createAsyncThunk<AgentDetail, SaveAgentArgs, ThunkConfig>(
  "agents/save",
  async (
    { agentId, formValues, saveMode, skillCopy, toolApproval, useLibrarySkill = false },
    { getState, rejectWithValue },
  ) => {
    try {
      // Refused before anything is saved: the agent isn't changed while its edits are dropped.
      if (skillCopy && skillCopy.baseSkillId === formValues.skillId) {
        throw notSupported("Editing an agent's own copy of a skill");
      }
      const state = getState() as RootState;
      const projectId = requireActiveProjectId(state);
      let savedAgent: AgentDetail;
      if (agentId) {
        // The update sends back backend-only settings (limits) held on the detail.
        const existingAgent =
          state.agents.detailsById[agentId] ?? (await fetchAgentDetail(projectId, agentId));
        savedAgent = await updateAgent(
          projectId,
          existingAgent,
          formValues,
          statusForSave(saveMode, existingAgent),
          { useLibrarySkill },
        );
      } else {
        savedAgent = await createAgent(projectId, formValues, statusForSave(saveMode, null));
      }
      // Approval is a tool setting: calls to a tool that requires it pause the run.
      if (toolApproval) {
        await Promise.all(
          toolApproval.tools.map((tool) =>
            saveToolApproval(projectId, tool, toolApproval.requiresApproval),
          ),
        );
      }
      if (!toolApproval) return savedAgent;
      return await fetchAgentDetail(projectId, savedAgent.id).catch(() => savedAgent);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "agents/save"));
    }
  },
);

export const changeAgentStatus = createAsyncThunk<
  AgentDetail,
  { agentId: string; status: AgentStatus },
  ThunkConfig
>("agents/changeStatus", async ({ agentId, status }, { getState, rejectWithValue }) => {
  try {
    const state = getState() as RootState;
    const projectId = requireActiveProjectId(state);
    const agent = state.agents.detailsById[agentId] ?? (await fetchAgentDetail(projectId, agentId));
    return await updateAgentStatus(projectId, agent, status);
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "agents/changeStatus"));
  }
});

interface SkillPreloadChange {
  agentId: string;
  skillId: string;
  preload: boolean;
}

export const changeAgentSkillPreload = createAsyncThunk<
  SkillPreloadChange,
  SkillPreloadChange,
  ThunkConfig
>("agents/changeSkillPreload", async (change, { getState, rejectWithValue }) => {
  try {
    const projectId = requireActiveProjectId(getState() as RootState);
    await updateAgentSkillPreload(projectId, change.agentId, change.skillId, change.preload);
    return change;
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "agents/changeSkillPreload"));
  }
});

export const removeAgent = createAsyncThunk<string, string, ThunkConfig>(
  "agents/remove",
  async (agentId, { getState, rejectWithValue }) => {
    try {
      await deleteAgent(requireActiveProjectId(getState() as RootState), agentId);
      return agentId;
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "agents/remove"));
    }
  },
);

function toSummary(detail: AgentDetail): AgentSummary {
  const { id, name, description, status, modelName, skills } = detail;
  return { id, name, description, status, modelName, skills };
}

function upsertDetail(state: AgentsState, detail: AgentDetail): void {
  state.detailsById[detail.id] = detail;
  state.detailStatusById[detail.id] = "succeeded";
  const existingIndex = state.summaries.findIndex((summary) => summary.id === detail.id);
  if (existingIndex === -1) {
    state.summaries.push(toSummary(detail));
  } else {
    state.summaries[existingIndex] = toSummary(detail);
  }
}

const agentsSlice = createSlice({
  name: "agents",
  initialState,
  reducers: {
    editorDraftStarted: (state, action: PayloadAction<AgentEditorDraft>) => {
      state.editorDraft = action.payload;
    },
    editorDraftFieldChanged: (
      state,
      action: PayloadAction<{ field: Exclude<keyof AgentFormValues, "toolIds">; value: string }>,
    ) => {
      if (!state.editorDraft) return;
      const { formValues } = state.editorDraft;
      // Models belong to a connection: choosing another one clears the model.
      if (
        action.payload.field === "llmConfigurationId" &&
        formValues.llmConfigurationId !== action.payload.value
      ) {
        formValues.modelName = "";
      }
      formValues[action.payload.field] = action.payload.value;
      // Switching skill invalidates any agent-specific copy made from the previous one.
      if (
        action.payload.field === "skillId" &&
        state.editorDraft.skillCopy?.baseSkillId !== action.payload.value
      ) {
        state.editorDraft.skillCopy = null;
      }
    },
    editorDraftToolsChanged: (state, action: PayloadAction<string[]>) => {
      if (state.editorDraft) state.editorDraft.formValues.toolIds = action.payload;
    },
    editorDraftApprovalChanged: (state, action: PayloadAction<boolean>) => {
      if (state.editorDraft) state.editorDraft.requiresApproval = action.payload;
    },
    editorDraftSkillCopySaved: (state, action: PayloadAction<AgentSkillCopy | null>) => {
      if (state.editorDraft) state.editorDraft.skillCopy = action.payload;
    },
    /**
     * A skill chosen in the form: the agent's own copy, or the Skill Library's version
     * (`useLibrarySkill`, which drops any copy edited in this draft).
     */
    editorDraftSkillChosen: (
      state,
      action: PayloadAction<{ skillId: string; useLibrarySkill: boolean }>,
    ) => {
      const draft = state.editorDraft;
      if (!draft) return;
      const { skillId, useLibrarySkill } = action.payload;
      if (useLibrarySkill || draft.skillCopy?.baseSkillId !== skillId) draft.skillCopy = null;
      draft.formValues.skillId = skillId;
      draft.useLibrarySkill = useLibrarySkill;
    },
    editorDraftCleared: (state) => {
      state.editorDraft = null;
    },
  },
  extraReducers: (builder) => {
    builder
      // Agents belong to a project: switching project drops everything loaded for the last one.
      .addCase(activeProjectChanged, () => initialState)
      .addCase(loadAgents.pending, (state) => {
        state.listStatus = "loading";
        state.listError = null;
      })
      .addCase(loadAgents.fulfilled, (state, action) => {
        state.listStatus = "succeeded";
        state.summaries = action.payload;
      })
      .addCase(loadAgents.rejected, (state, action) => {
        state.listStatus = "failed";
        state.listError = action.payload ?? null;
      })
      .addCase(loadAgentDetail.pending, (state, action) => {
        state.detailStatusById[action.meta.arg] = "loading";
        delete state.detailErrorById[action.meta.arg];
      })
      .addCase(loadAgentDetail.fulfilled, (state, action) => {
        upsertDetail(state, action.payload);
      })
      .addCase(loadAgentDetail.rejected, (state, action) => {
        state.detailStatusById[action.meta.arg] = "failed";
        if (action.payload) state.detailErrorById[action.meta.arg] = action.payload;
      })
      .addCase(saveAgent.fulfilled, (state, action) => {
        upsertDetail(state, action.payload);
        // A saved copy is read again the next time it is shown.
        const prefix = agentSkillCopyKey(action.payload.id, "");
        Object.keys(state.skillCopiesByKey)
          .filter((key) => key.startsWith(prefix))
          .forEach((key) => delete state.skillCopiesByKey[key]);
      })
      .addCase(loadAgentSkillCopy.fulfilled, (state, action) => {
        const { agentId, skillId } = action.meta.arg;
        state.skillCopiesByKey[agentSkillCopyKey(agentId, skillId)] = action.payload;
      })
      .addCase(changeAgentStatus.fulfilled, (state, action) => {
        upsertDetail(state, action.payload);
      })
      .addCase(changeAgentSkillPreload.fulfilled, (state, action) => {
        const { agentId, skillId, preload } = action.payload;
        const holders = [
          state.detailsById[agentId],
          state.summaries.find((summary) => summary.id === agentId),
        ];
        for (const holder of holders) {
          const skill = holder?.skills.find((candidate) => candidate.id === skillId);
          if (skill) skill.preload = preload;
        }
      })
      .addCase(removeAgent.fulfilled, (state, action) => {
        state.summaries = state.summaries.filter((summary) => summary.id !== action.payload);
        delete state.detailsById[action.payload];
        delete state.detailStatusById[action.payload];
        delete state.detailErrorById[action.payload];
      });
  },
});

export const {
  editorDraftStarted,
  editorDraftFieldChanged,
  editorDraftToolsChanged,
  editorDraftSkillCopySaved,
  editorDraftSkillChosen,
  editorDraftApprovalChanged,
  editorDraftCleared,
} = agentsSlice.actions;
export const agentsReducer = agentsSlice.reducer;

export const selectAgentSummaries = (state: RootState) => state.agents.summaries;
export const selectAgentListStatus = (state: RootState) => state.agents.listStatus;
export const selectAgentListError = (state: RootState) => state.agents.listError;
export const selectAgentDetail = (state: RootState, agentId: string) =>
  state.agents.detailsById[agentId] ?? null;
export const selectAgentDetailStatus = (state: RootState, agentId: string) =>
  state.agents.detailStatusById[agentId] ?? "idle";
export const selectAgentDetailError = (state: RootState, agentId: string) =>
  state.agents.detailErrorById[agentId] ?? null;
export const selectAgentEditorDraft = (state: RootState) => state.agents.editorDraft;
export const selectAgentSkillCopy = (state: RootState, agentId: string, skillId: string) =>
  state.agents.skillCopiesByKey[agentSkillCopyKey(agentId, skillId)] ?? null;
