import { createAsyncThunk, createSlice } from "@reduxjs/toolkit";
import type { SerializedAppError } from "../../../errors";
import type { RootState } from "../../../store/store";
import {
  toRejectedValue,
  type RequestStatus,
  type ThunkConfig,
  unlessRecentlyReceived,
} from "../../../store/thunkHelpers";
import { activeProjectChanged, requireActiveProjectId } from "../../projects";
import {
  createWorkflow,
  deleteWorkflow,
  duplicateWorkflow,
  fetchWorkflowDetail,
  fetchWorkflows,
  fetchWorkflowTypes,
  saveWorkflowDetails,
  saveWorkflowOrchestration,
  saveWorkflowSteps,
  updateWorkflowStatus,
} from "../api/workflowsApi";
import type {
  CreateWorkflowFormValues,
  OrchestrationSettings,
  WorkflowDetail,
  WorkflowDetailsFormValues,
  WorkflowStatus,
  WorkflowStepDraft,
  WorkflowSummary,
  WorkflowType,
} from "../types";

interface WorkflowsState {
  summaries: WorkflowSummary[];
  listStatus: RequestStatus;
  listError: SerializedAppError | null;
  /** The list request whose result is current; an older request's result is dropped. */
  listRequestId: string | null;
  detailsById: Record<string, WorkflowDetail>;
  detailStatusById: Record<string, RequestStatus>;
  detailErrorById: Record<string, SerializedAppError>;
  /** Global (not per project), so they survive a project switch. */
  workflowTypes: WorkflowType[];
  workflowTypesStatus: RequestStatus;
}

const initialState: WorkflowsState = {
  summaries: [],
  listStatus: "idle",
  listError: null,
  listRequestId: null,
  detailsById: {},
  detailStatusById: {},
  detailErrorById: {},
  workflowTypes: [],
  workflowTypesStatus: "idle",
};

/** `PUT` replaces the whole workflow, so updates start from the full detail. */
async function getWorkflowDetail(state: RootState, projectId: string, workflowId: string) {
  return state.workflows.detailsById[workflowId] ?? fetchWorkflowDetail(projectId, workflowId);
}

export const loadWorkflows = createAsyncThunk<WorkflowSummary[], void, ThunkConfig>(
  "workflows/loadList",
  async (_, { getState, rejectWithValue }) => {
    try {
      return await fetchWorkflows(requireActiveProjectId(getState() as RootState));
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "workflows/loadList"));
    }
  },
);

export const loadWorkflowDetail = createAsyncThunk<WorkflowDetail, string, ThunkConfig>(
  "workflows/loadDetail",
  async (workflowId, { getState, rejectWithValue }) => {
    try {
      return await fetchWorkflowDetail(requireActiveProjectId(getState() as RootState), workflowId);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "workflows/loadDetail"));
    }
  },
  {
    condition: unlessRecentlyReceived("workflows", (state, id) => selectWorkflowDetail(state, id)),
  },
);

export const addWorkflow = createAsyncThunk<WorkflowDetail, CreateWorkflowFormValues, ThunkConfig>(
  "workflows/create",
  async (formValues, { getState, rejectWithValue }) => {
    try {
      return await createWorkflow(requireActiveProjectId(getState() as RootState), formValues);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "workflows/create"));
    }
  },
);

export const copyWorkflow = createAsyncThunk<
  WorkflowDetail,
  Pick<WorkflowSummary, "id" | "name"> & { phaseId: string },
  ThunkConfig
>("workflows/duplicate", async (workflow, { getState, rejectWithValue }) => {
  try {
    return await duplicateWorkflow(
      requireActiveProjectId(getState() as RootState),
      workflow.id,
      `${workflow.name} (copy)`,
      workflow.phaseId,
    );
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "workflows/duplicate"));
  }
});

export const changeWorkflowStatus = createAsyncThunk<
  WorkflowDetail,
  { workflowId: string; status: WorkflowStatus },
  ThunkConfig
>("workflows/changeStatus", async ({ workflowId, status }, { getState, rejectWithValue }) => {
  try {
    return await updateWorkflowStatus(
      requireActiveProjectId(getState() as RootState),
      workflowId,
      status,
    );
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "workflows/changeStatus"));
  }
});

export const removeWorkflow = createAsyncThunk<string, string, ThunkConfig>(
  "workflows/remove",
  async (workflowId, { getState, rejectWithValue }) => {
    try {
      await deleteWorkflow(requireActiveProjectId(getState() as RootState), workflowId);
      return workflowId;
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "workflows/remove"));
    }
  },
);

export const saveSteps = createAsyncThunk<
  WorkflowDetail,
  { workflowId: string; steps: readonly WorkflowStepDraft[]; workflowTypeId: string },
  ThunkConfig
>(
  "workflows/saveSteps",
  async ({ workflowId, steps, workflowTypeId }, { getState, rejectWithValue }) => {
    try {
      const state = getState() as RootState;
      const projectId = requireActiveProjectId(state);
      const workflow = await getWorkflowDetail(state, projectId, workflowId);
      return await saveWorkflowSteps(projectId, workflow, steps, workflowTypeId);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "workflows/saveSteps"));
    }
  },
);

export const saveOrchestration = createAsyncThunk<
  WorkflowDetail,
  { workflowId: string; orchestration: OrchestrationSettings; workflowType: WorkflowType },
  ThunkConfig
>(
  "workflows/saveOrchestration",
  async ({ workflowId, orchestration, workflowType }, { getState, rejectWithValue }) => {
    try {
      const state = getState() as RootState;
      const projectId = requireActiveProjectId(state);
      const workflow = await getWorkflowDetail(state, projectId, workflowId);
      return await saveWorkflowOrchestration(projectId, workflow, orchestration, workflowType);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "workflows/saveOrchestration"));
    }
  },
);

export const saveDetails = createAsyncThunk<
  WorkflowDetail,
  { workflowId: string; details: WorkflowDetailsFormValues },
  ThunkConfig
>("workflows/saveDetails", async ({ workflowId, details }, { getState, rejectWithValue }) => {
  try {
    const state = getState() as RootState;
    const projectId = requireActiveProjectId(state);
    const workflow = await getWorkflowDetail(state, projectId, workflowId);
    return await saveWorkflowDetails(projectId, workflow, details);
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "workflows/saveDetails"));
  }
});

export const loadWorkflowTypes = createAsyncThunk<WorkflowType[], void, ThunkConfig>(
  "workflows/loadTypes",
  async (_, { getState, rejectWithValue }) => {
    try {
      // The registry is the backend's; any project the user can read answers with the same list.
      return await fetchWorkflowTypes(requireActiveProjectId(getState() as RootState));
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "workflows/loadTypes"));
    }
  },
);

function toSummary(detail: WorkflowDetail): WorkflowSummary {
  const { id, name, description, status, version, runCount, approvedScope, lastRunAt } = detail;
  const { assignedRoles, phase } = detail;
  return {
    id,
    name,
    description,
    status,
    version,
    runCount,
    approvedScope,
    lastRunAt,
    assignedRoles,
    phase,
  };
}

function upsertDetail(state: WorkflowsState, detail: WorkflowDetail): void {
  state.detailsById[detail.id] = detail;
  state.detailStatusById[detail.id] = "succeeded";
  delete state.detailErrorById[detail.id];
  const existingIndex = state.summaries.findIndex((summary) => summary.id === detail.id);
  if (existingIndex === -1) {
    state.summaries.push(toSummary(detail));
  } else {
    state.summaries[existingIndex] = toSummary(detail);
  }
}

const workflowsSlice = createSlice({
  name: "workflows",
  initialState,
  reducers: {},
  extraReducers: (builder) => {
    builder
      // Workflows belong to a project: switching project drops what was loaded for the last one.
      .addCase(activeProjectChanged, (state) => ({
        ...initialState,
        workflowTypes: state.workflowTypes,
        workflowTypesStatus: state.workflowTypesStatus,
      }))
      .addCase(loadWorkflowTypes.pending, (state) => {
        state.workflowTypesStatus = "loading";
      })
      .addCase(loadWorkflowTypes.fulfilled, (state, action) => {
        state.workflowTypesStatus = "succeeded";
        state.workflowTypes = action.payload;
      })
      .addCase(loadWorkflowTypes.rejected, (state) => {
        state.workflowTypesStatus = "failed";
      })
      .addCase(loadWorkflows.pending, (state, action) => {
        state.listStatus = "loading";
        state.listError = null;
        state.listRequestId = action.meta.requestId;
      })
      .addCase(loadWorkflows.fulfilled, (state, action) => {
        // A slow response for the previous project must not replace the current one's list.
        if (action.meta.requestId !== state.listRequestId) return;
        state.listStatus = "succeeded";
        state.summaries = action.payload;
      })
      .addCase(loadWorkflows.rejected, (state, action) => {
        if (action.meta.requestId !== state.listRequestId) return;
        state.listStatus = "failed";
        state.listError = action.payload ?? null;
      })
      .addCase(loadWorkflowDetail.pending, (state, action) => {
        state.detailStatusById[action.meta.arg] = "loading";
      })
      .addCase(loadWorkflowDetail.fulfilled, (state, action) => {
        upsertDetail(state, action.payload);
      })
      .addCase(loadWorkflowDetail.rejected, (state, action) => {
        state.detailStatusById[action.meta.arg] = "failed";
        if (action.payload) state.detailErrorById[action.meta.arg] = action.payload;
      })
      .addCase(addWorkflow.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(copyWorkflow.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(changeWorkflowStatus.fulfilled, (state, action) =>
        upsertDetail(state, action.payload),
      )
      .addCase(saveSteps.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(saveOrchestration.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(saveDetails.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(removeWorkflow.fulfilled, (state, action) => {
        const workflowId = action.payload;
        state.summaries = state.summaries.filter((summary) => summary.id !== workflowId);
        delete state.detailsById[workflowId];
        delete state.detailStatusById[workflowId];
      });
  },
});

export const workflowsReducer = workflowsSlice.reducer;

export const selectWorkflowSummaries = (state: RootState) => state.workflows.summaries;
export const selectWorkflowListStatus = (state: RootState) => state.workflows.listStatus;
export const selectWorkflowListError = (state: RootState) => state.workflows.listError;
export const selectWorkflowDetail = (state: RootState, workflowId: string) =>
  state.workflows.detailsById[workflowId] ?? null;
export const selectWorkflowDetailStatus = (state: RootState, workflowId: string) =>
  state.workflows.detailStatusById[workflowId] ?? "idle";
export const selectWorkflowDetailError = (state: RootState, workflowId: string) =>
  state.workflows.detailErrorById[workflowId] ?? null;
export const selectWorkflowTypes = (state: RootState) => state.workflows.workflowTypes;
export const selectWorkflowTypesStatus = (state: RootState) => state.workflows.workflowTypesStatus;
