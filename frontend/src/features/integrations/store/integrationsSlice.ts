import { createAsyncThunk, createSlice } from "@reduxjs/toolkit";
import { apiConfig } from "../../../api/apiConfig";
import type { SerializedAppError } from "../../../errors";
import type { RootState } from "../../../store/store";
import { toRejectedValue, type RequestStatus, type ThunkConfig } from "../../../store/thunkHelpers";
import { activeProjectChanged, requireActiveProjectId } from "../../projects";
import {
  approveCatalogTool,
  createIntegration,
  deleteIntegration,
  disconnectIntegration,
  fetchCatalogTools,
  fetchIntegration,
  fetchIntegrationDescriptor,
  fetchIntegrations,
  rejectCatalogTool,
  removeMyCredential,
  saveMyCredential,
  setCatalogToolActive,
  synchroniseIntegration,
  testIntegration,
  updateIntegration,
} from "../api/integrationsApi";
import type {
  CatalogTool,
  ConnectionTestResult,
  CredentialValues,
  Integration,
  IntegrationDescriptor,
  IntegrationFormValues,
  ReviewFormValues,
  SyncResult,
} from "../types";

interface IntegrationsState {
  integrations: Integration[];
  listStatus: RequestStatus;
  listError: SerializedAppError | null;
  descriptor: IntegrationDescriptor | null;
  descriptorError: SerializedAppError | null;
  toolsById: Record<string, CatalogTool[]>;
  toolsStatusById: Record<string, RequestStatus>;
  toolsErrorById: Record<string, SerializedAppError>;
}

const initialState: IntegrationsState = {
  integrations: [],
  listStatus: "idle",
  listError: null,
  descriptor: null,
  descriptorError: null,
  toolsById: {},
  toolsStatusById: {},
  toolsErrorById: {},
};

function projectOf(getState: () => unknown): string {
  return requireActiveProjectId(getState() as RootState);
}

export const loadIntegrations = createAsyncThunk<Integration[], void, ThunkConfig>(
  "integrations/loadList",
  async (_, { getState, rejectWithValue }) => {
    try {
      return await fetchIntegrations(projectOf(getState));
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "integrations/loadList"));
    }
  },
);

export const loadIntegrationDescriptor = createAsyncThunk<IntegrationDescriptor, void, ThunkConfig>(
  "integrations/loadDescriptor",
  async (_, { getState, rejectWithValue }) => {
    try {
      return await fetchIntegrationDescriptor(projectOf(getState));
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "integrations/loadDescriptor"));
    }
  },
);

export const loadCatalogTools = createAsyncThunk<CatalogTool[], string, ThunkConfig>(
  "integrations/loadTools",
  async (integrationId, { getState, rejectWithValue }) => {
    try {
      return await fetchCatalogTools(projectOf(getState), integrationId);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "integrations/loadTools"));
    }
  },
);

/** A connection and its tools as they are now, after an operation changed them. */
interface Refreshed {
  integration: Integration;
  tools: CatalogTool[];
}

async function refresh(projectId: string, integrationId: string): Promise<Refreshed> {
  const [integration, tools] = await Promise.all([
    fetchIntegration(projectId, integrationId),
    fetchCatalogTools(projectId, integrationId),
  ]);
  return { integration, tools };
}

interface SaveIntegrationArgs {
  existing: Integration | null;
  values: IntegrationFormValues;
}

export const saveIntegration = createAsyncThunk<Integration, SaveIntegrationArgs, ThunkConfig>(
  "integrations/save",
  async ({ existing, values }, { getState, rejectWithValue }) => {
    try {
      const projectId = projectOf(getState);
      return existing
        ? await updateIntegration(projectId, existing, values)
        : await createIntegration(projectId, values);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "integrations/save"));
    }
  },
);

export const removeIntegration = createAsyncThunk<string, string, ThunkConfig>(
  "integrations/remove",
  async (integrationId, { getState, rejectWithValue }) => {
    try {
      await deleteIntegration(projectOf(getState), integrationId);
      return integrationId;
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "integrations/remove"));
    }
  },
);

function operationTimeoutMs(state: RootState): number {
  const seconds = state.integrations.descriptor?.operationTimeoutSeconds ?? 0;
  return seconds * 1000 + apiConfig.requestTimeoutMs;
}

type Outcome<TResult> = Refreshed & { result: TResult };

export const checkIntegration = createAsyncThunk<
  Outcome<ConnectionTestResult>,
  string,
  ThunkConfig
>("integrations/test", async (integrationId, { getState, rejectWithValue }) => {
  try {
    const projectId = projectOf(getState);
    const timeoutMs = operationTimeoutMs(getState() as RootState);
    const result = await testIntegration(projectId, integrationId, timeoutMs);
    return { result, ...(await refresh(projectId, integrationId)) };
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "integrations/test"));
  }
});

export const syncIntegration = createAsyncThunk<Outcome<SyncResult>, string, ThunkConfig>(
  "integrations/sync",
  async (integrationId, { dispatch, getState, rejectWithValue }) => {
    try {
      const projectId = projectOf(getState);
      const timeoutMs = operationTimeoutMs(getState() as RootState);
      const result = await synchroniseIntegration(projectId, integrationId, timeoutMs);
      return { result, ...(await refresh(projectId, integrationId)) };
    } catch (thrownError) {
      // A failed synchronisation records why on the connection: show that too.
      void dispatch(reloadIntegration(integrationId));
      return rejectWithValue(toRejectedValue(thrownError, "integrations/sync"));
    }
  },
);

export const reloadIntegration = createAsyncThunk<Refreshed, string, ThunkConfig>(
  "integrations/reload",
  async (integrationId, { getState, rejectWithValue }) => {
    try {
      return await refresh(projectOf(getState), integrationId);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "integrations/reload"));
    }
  },
);

interface ConnectAccountArgs {
  integrationId: string;
  credential: CredentialValues;
  /** Testing the connection needs the permission to manage tools. */
  shouldTest: boolean;
}

/** A connection after the viewer connected their account; `result` when it was tested with it. */
type ConnectedAccount = Refreshed & { result: ConnectionTestResult | null };

/** Stores the viewer's own credential and, when they may, tests the connection with it. */
export const connectAccount = createAsyncThunk<ConnectedAccount, ConnectAccountArgs, ThunkConfig>(
  "integrations/connectAccount",
  async ({ integrationId, credential, shouldTest }, { dispatch, getState, rejectWithValue }) => {
    try {
      const projectId = projectOf(getState);
      await saveMyCredential(projectId, integrationId, credential);
      if (!shouldTest) return { result: null, ...(await refresh(projectId, integrationId)) };
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "integrations/connectAccount"));
    }
    try {
      return await dispatch(checkIntegration(integrationId)).unwrap();
    } catch (testError) {
      // The credential is stored; only the test that followed could not be run.
      void dispatch(reloadIntegration(integrationId));
      return rejectWithValue(testError as SerializedAppError);
    }
  },
);

export const disconnectAccount = createAsyncThunk<Refreshed, string, ThunkConfig>(
  "integrations/disconnectAccount",
  async (integrationId, { getState, rejectWithValue }) => {
    try {
      const projectId = projectOf(getState);
      await removeMyCredential(projectId, integrationId);
      return await refresh(projectId, integrationId);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "integrations/disconnectAccount"));
    }
  },
);

export const disconnect = createAsyncThunk<Refreshed, string, ThunkConfig>(
  "integrations/disconnect",
  async (integrationId, { getState, rejectWithValue }) => {
    try {
      const projectId = projectOf(getState);
      await disconnectIntegration(projectId, integrationId);
      return await refresh(projectId, integrationId);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "integrations/disconnect"));
    }
  },
);

export type ReviewDecision =
  | { kind: "approve"; definitionId: string; values: ReviewFormValues }
  | { kind: "reject"; definitionId: string };

interface ReviewArgs {
  integrationId: string;
  catalogToolId: string;
  decision: ReviewDecision;
}

export const reviewTool = createAsyncThunk<Refreshed, ReviewArgs, ThunkConfig>(
  "integrations/review",
  async ({ integrationId, catalogToolId, decision }, { dispatch, getState, rejectWithValue }) => {
    try {
      const projectId = projectOf(getState);
      if (decision.kind === "reject") {
        await rejectCatalogTool(projectId, integrationId, catalogToolId, decision.definitionId);
      } else {
        await approveCatalogTool(
          projectId,
          integrationId,
          catalogToolId,
          decision.definitionId,
          decision.values,
        );
        if (decision.values.activate) {
          await setCatalogToolActive(projectId, integrationId, catalogToolId, true);
        }
      }
      return await refresh(projectId, integrationId);
    } catch (thrownError) {
      // The review may be stale, or approved but not activated: show what is there now.
      void dispatch(reloadIntegration(integrationId));
      return rejectWithValue(toRejectedValue(thrownError, "integrations/review"));
    }
  },
);

interface ActivationArgs {
  integrationId: string;
  catalogToolId: string;
  isActive: boolean;
}

export const changeToolActivation = createAsyncThunk<Refreshed, ActivationArgs, ThunkConfig>(
  "integrations/activation",
  async ({ integrationId, catalogToolId, isActive }, { getState, rejectWithValue }) => {
    try {
      const projectId = projectOf(getState);
      await setCatalogToolActive(projectId, integrationId, catalogToolId, isActive);
      return await refresh(projectId, integrationId);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "integrations/activation"));
    }
  },
);

function upsert(state: IntegrationsState, integration: Integration): void {
  const existingIndex = state.integrations.findIndex((known) => known.id === integration.id);
  if (existingIndex === -1) state.integrations.push(integration);
  else state.integrations[existingIndex] = integration;
}

const integrationsSlice = createSlice({
  name: "integrations",
  initialState,
  reducers: {},
  extraReducers: (builder) => {
    builder
      // Integrations belong to a project: switching project drops what was loaded for the last one.
      .addCase(activeProjectChanged, () => initialState)
      .addCase(loadIntegrations.pending, (state) => {
        state.listStatus = "loading";
        state.listError = null;
      })
      .addCase(loadIntegrations.fulfilled, (state, action) => {
        state.listStatus = "succeeded";
        state.integrations = action.payload;
      })
      .addCase(loadIntegrations.rejected, (state, action) => {
        state.listStatus = "failed";
        state.listError = action.payload ?? null;
      })
      .addCase(loadIntegrationDescriptor.pending, (state) => {
        state.descriptorError = null;
      })
      .addCase(loadIntegrationDescriptor.fulfilled, (state, action) => {
        state.descriptor = action.payload;
      })
      .addCase(loadIntegrationDescriptor.rejected, (state, action) => {
        state.descriptorError = action.payload ?? null;
      })
      .addCase(loadCatalogTools.pending, (state, action) => {
        state.toolsStatusById[action.meta.arg] = "loading";
        delete state.toolsErrorById[action.meta.arg];
      })
      .addCase(loadCatalogTools.fulfilled, (state, action) => {
        state.toolsStatusById[action.meta.arg] = "succeeded";
        state.toolsById[action.meta.arg] = action.payload;
      })
      .addCase(loadCatalogTools.rejected, (state, action) => {
        state.toolsStatusById[action.meta.arg] = "failed";
        if (action.payload) state.toolsErrorById[action.meta.arg] = action.payload;
      })
      .addCase(saveIntegration.fulfilled, (state, action) => {
        upsert(state, action.payload);
        // Changing an address or authentication changes the tools as well.
        delete state.toolsStatusById[action.payload.id];
      })
      .addCase(removeIntegration.fulfilled, (state, action) => {
        state.integrations = state.integrations.filter((known) => known.id !== action.payload);
        delete state.toolsById[action.payload];
        delete state.toolsStatusById[action.payload];
      })
      .addMatcher(
        (action): action is { type: string; payload: Refreshed } =>
          [
            checkIntegration,
            syncIntegration,
            reloadIntegration,
            connectAccount,
            disconnectAccount,
            disconnect,
            reviewTool,
            changeToolActivation,
          ].some((thunk) => thunk.fulfilled.match(action)),
        (state, action) => {
          const { integration, tools } = action.payload;
          upsert(state, integration);
          state.toolsById[integration.id] = tools;
          state.toolsStatusById[integration.id] = "succeeded";
          delete state.toolsErrorById[integration.id];
        },
      );
  },
});

export const integrationsReducer = integrationsSlice.reducer;

export const selectIntegrations = (state: RootState) => state.integrations.integrations;
export const selectIntegrationListStatus = (state: RootState) => state.integrations.listStatus;
export const selectIntegrationListError = (state: RootState) => state.integrations.listError;
export const selectIntegrationDescriptor = (state: RootState) => state.integrations.descriptor;
export const selectIntegrationDescriptorError = (state: RootState) =>
  state.integrations.descriptorError;
export const selectCatalogTools = (state: RootState, integrationId: string) =>
  state.integrations.toolsById[integrationId];
export const selectCatalogToolsStatus = (state: RootState, integrationId: string): RequestStatus =>
  state.integrations.toolsStatusById[integrationId] ?? "idle";
export const selectCatalogToolsError = (state: RootState, integrationId: string) =>
  state.integrations.toolsErrorById[integrationId] ?? null;
