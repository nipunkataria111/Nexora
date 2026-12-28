import { createAsyncThunk, createSlice } from "@reduxjs/toolkit";
import type { SerializedAppError } from "../../../errors";
import type { RootState } from "../../../store/store";
import { toRejectedValue, type RequestStatus, type ThunkConfig } from "../../../store/thunkHelpers";
import {
  createLlmConfiguration,
  deleteLlmConfiguration,
  fetchLlmConfigurationDetail,
  fetchLlmConfigurations,
  testSavedLlmConnection,
  updateLlmConfiguration,
} from "../api/llmConfigurationsApi";
import type {
  ConnectionTestResult,
  LlmConfigurationDetail,
  LlmConfigurationFormValues,
  LlmConfigurationSummary,
  LlmConnectionStatus,
} from "../types";

interface LlmConfigurationsState {
  summaries: LlmConfigurationSummary[];
  listStatus: RequestStatus;
  listError: SerializedAppError | null;
  detailsById: Record<string, LlmConfigurationDetail>;
  detailStatusById: Record<string, RequestStatus>;
  detailErrorById: Record<string, SerializedAppError>;
  /** Connection results from tests run this session, keyed by configuration id. */
  testedStatusById: Record<string, LlmConnectionStatus>;
}

const initialState: LlmConfigurationsState = {
  summaries: [],
  listStatus: "idle",
  listError: null,
  detailsById: {},
  detailStatusById: {},
  detailErrorById: {},
  testedStatusById: {},
};

export const loadLlmConfigurations = createAsyncThunk<LlmConfigurationSummary[], void, ThunkConfig>(
  "llmConfigurations/loadList",
  async (_, { rejectWithValue }) => {
    try {
      return await fetchLlmConfigurations();
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "llmConfigurations/loadList"));
    }
  },
);

export const loadLlmConfigurationDetail = createAsyncThunk<
  LlmConfigurationDetail,
  string,
  ThunkConfig
>("llmConfigurations/loadDetail", async (configurationId, { rejectWithValue }) => {
  try {
    return await fetchLlmConfigurationDetail(configurationId);
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "llmConfigurations/loadDetail"));
  }
});

interface SaveLlmConfigurationArgs {
  configurationId: string | null;
  formValues: LlmConfigurationFormValues;
}

export const saveLlmConfiguration = createAsyncThunk<
  LlmConfigurationDetail,
  SaveLlmConfigurationArgs,
  ThunkConfig
>(
  "llmConfigurations/save",
  async ({ configurationId, formValues }, { getState, rejectWithValue }) => {
    try {
      if (!configurationId) return await createLlmConfiguration(formValues);
      // The update keeps the backend's `name`, which lives on the detail.
      const existingDetail =
        (getState() as RootState).llmConfigurations.detailsById[configurationId] ??
        (await fetchLlmConfigurationDetail(configurationId));
      return await updateLlmConfiguration(existingDetail, formValues);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "llmConfigurations/save"));
    }
  },
);

export const removeLlmConfiguration = createAsyncThunk<string, string, ThunkConfig>(
  "llmConfigurations/remove",
  async (configurationId, { rejectWithValue }) => {
    try {
      await deleteLlmConfiguration(configurationId);
      return configurationId;
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "llmConfigurations/remove"));
    }
  },
);

export const retestLlmConfiguration = createAsyncThunk<
  { configurationId: string; result: ConnectionTestResult },
  string,
  ThunkConfig
>("llmConfigurations/retest", async (configurationId, { rejectWithValue }) => {
  try {
    return { configurationId, result: await testSavedLlmConnection(configurationId) };
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "llmConfigurations/retest"));
  }
});

/** The backend doesn't store test results; the last result this session is shown as status. */
function applyTestedStatus(
  state: LlmConfigurationsState,
  configurationId: string,
  status: LlmConnectionStatus,
): void {
  state.testedStatusById[configurationId] = status;
  const summary = state.summaries.find((candidate) => candidate.id === configurationId);
  if (summary) summary.status = status;
  const detail = state.detailsById[configurationId];
  if (detail) detail.status = status;
}

function toSummary(detail: LlmConfigurationDetail): LlmConfigurationSummary {
  const { id, provider, providerKey, endpoint, status, isDefault } = detail;
  return { id, provider, providerKey, endpoint, status, isDefault };
}

function upsertDetail(state: LlmConfigurationsState, fetchedDetail: LlmConfigurationDetail): void {
  const detail = { ...fetchedDetail, status: state.testedStatusById[fetchedDetail.id] ?? null };
  state.detailsById[detail.id] = detail;
  state.detailStatusById[detail.id] = "succeeded";
  const summary = toSummary(detail);
  const existingIndex = state.summaries.findIndex((existing) => existing.id === detail.id);
  if (existingIndex === -1) {
    state.summaries.push(summary);
  } else {
    state.summaries[existingIndex] = summary;
  }
}

const llmConfigurationsSlice = createSlice({
  name: "llmConfigurations",
  initialState,
  reducers: {},
  extraReducers: (builder) => {
    builder
      .addCase(loadLlmConfigurations.pending, (state) => {
        state.listStatus = "loading";
        state.listError = null;
      })
      .addCase(loadLlmConfigurations.fulfilled, (state, action) => {
        state.listStatus = "succeeded";
        state.summaries = action.payload.map((summary) => ({
          ...summary,
          status: state.testedStatusById[summary.id] ?? null,
        }));
      })
      .addCase(loadLlmConfigurations.rejected, (state, action) => {
        state.listStatus = "failed";
        state.listError = action.payload ?? null;
      })
      .addCase(loadLlmConfigurationDetail.pending, (state, action) => {
        state.detailStatusById[action.meta.arg] = "loading";
        delete state.detailErrorById[action.meta.arg];
      })
      .addCase(loadLlmConfigurationDetail.fulfilled, (state, action) => {
        upsertDetail(state, action.payload);
      })
      .addCase(loadLlmConfigurationDetail.rejected, (state, action) => {
        state.detailStatusById[action.meta.arg] = "failed";
        if (action.payload) state.detailErrorById[action.meta.arg] = action.payload;
      })
      .addCase(saveLlmConfiguration.fulfilled, (state, action) => {
        upsertDetail(state, action.payload);
      })
      .addCase(retestLlmConfiguration.fulfilled, (state, action) => {
        const { configurationId, result } = action.payload;
        applyTestedStatus(state, configurationId, result.hasPassed ? "connected" : "disconnected");
      })
      .addCase(removeLlmConfiguration.fulfilled, (state, action) => {
        const removedId = action.payload;
        state.summaries = state.summaries.filter((summary) => summary.id !== removedId);
        delete state.detailsById[removedId];
        delete state.detailStatusById[removedId];
        delete state.detailErrorById[removedId];
      });
  },
});

export const llmConfigurationsReducer = llmConfigurationsSlice.reducer;

export const selectLlmConfigurationSummaries = (state: RootState) =>
  state.llmConfigurations.summaries;
export const selectLlmConfigurationListStatus = (state: RootState) =>
  state.llmConfigurations.listStatus;
export const selectLlmConfigurationListError = (state: RootState) =>
  state.llmConfigurations.listError;
export const selectLlmConfigurationDetail = (state: RootState, configurationId: string) =>
  state.llmConfigurations.detailsById[configurationId] ?? null;
export const selectLlmConfigurationDetailStatus = (state: RootState, configurationId: string) =>
  state.llmConfigurations.detailStatusById[configurationId] ?? "idle";
export const selectLlmConfigurationDetailError = (state: RootState, configurationId: string) =>
  state.llmConfigurations.detailErrorById[configurationId] ?? null;
