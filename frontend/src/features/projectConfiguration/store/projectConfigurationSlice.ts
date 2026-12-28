import { createAsyncThunk, createSlice } from "@reduxjs/toolkit";
import type { SerializedAppError } from "../../../errors";
import type { RootState } from "../../../store/store";
import {
  toRejectedValue,
  type RequestStatus,
  type ThunkConfig,
  unlessRecentlyReceived,
} from "../../../store/thunkHelpers";
import {
  createProject,
  deleteProject,
  fetchProjectDetail,
  fetchProjectFormOptions,
  fetchProjectRowExtras,
  fetchProjectSummaries,
  updateProject,
} from "../api/projectConfigurationApi";
import { fetchApprovedUsers, fetchFunctionalRoles } from "../api/peopleApi";
import type {
  ApplicationUser,
  CreateProjectFormValues,
  FunctionalRole,
  ProjectDetail,
  ProjectFormOptions,
  ProjectSummary,
  ProjectUpdate,
} from "../types";

/** The list column `GET /projects` doesn't include, read from each project's members. */
export type ProjectRowExtras = Pick<ProjectSummary, "roleCounts">;

/** How long a row's extras are reused before the list fetches them again. */
const ROW_EXTRAS_REUSE_MS = 5 * 60_000;

interface RowExtrasEntry {
  /** null when they couldn't be loaded: the row keeps its blank cells. */
  extras: ProjectRowExtras | null;
  fetchedAt: number;
}

interface ProjectConfigurationState {
  summaries: ProjectSummary[];
  listStatus: RequestStatus;
  listError: SerializedAppError | null;
  detailsById: Record<string, ProjectDetail>;
  detailStatusById: Record<string, RequestStatus>;
  detailErrorById: Record<string, SerializedAppError>;
  formOptions: ProjectFormOptions | null;
  formOptionsStatus: RequestStatus;
  /** Approved users for the project manager picker; loaded once, only where it's shown. */
  users: ApplicationUser[];
  usersStatus: RequestStatus;
  usersError: SerializedAppError | null;
  /** Functional role names for members; loaded once, only when members are edited. */
  functionalRoles: FunctionalRole[];
  functionalRolesStatus: RequestStatus;
  functionalRolesError: SerializedAppError | null;
  /** Per-row list extras, kept across visits to the list so they aren't refetched each time. */
  rowExtrasById: Record<string, RowExtrasEntry>;
  rowExtrasLoadingIds: string[];
}

const initialState: ProjectConfigurationState = {
  summaries: [],
  listStatus: "idle",
  listError: null,
  detailsById: {},
  detailStatusById: {},
  detailErrorById: {},
  formOptions: null,
  formOptionsStatus: "idle",
  users: [],
  usersStatus: "idle",
  usersError: null,
  rowExtrasById: {},
  rowExtrasLoadingIds: [],
  functionalRoles: [],
  functionalRolesStatus: "idle",
  functionalRolesError: null,
};

export const loadProjectUsers = createAsyncThunk<ApplicationUser[], void, ThunkConfig>(
  "projectConfiguration/loadUsers",
  async (_, { rejectWithValue }) => {
    try {
      return await fetchApprovedUsers();
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "projectConfiguration/loadUsers"));
    }
  },
  {
    // Fetched once per session: skips while a request is in flight or after it succeeded.
    condition: (_, { getState }) => {
      const status = (getState() as RootState).projectConfiguration.usersStatus;
      return status !== "loading" && status !== "succeeded";
    },
  },
);

export const loadFunctionalRoles = createAsyncThunk<FunctionalRole[], void, ThunkConfig>(
  "projectConfiguration/loadRoles",
  async (_, { rejectWithValue }) => {
    try {
      return await fetchFunctionalRoles();
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "projectConfiguration/loadRoles"));
    }
  },
  {
    // Fetched once per session: skips while a request is in flight or after it succeeded.
    condition: (_, { getState }) => {
      const status = (getState() as RootState).projectConfiguration.functionalRolesStatus;
      return status !== "loading" && status !== "succeeded";
    },
  },
);

/**
 * One list row's extras (one or two requests). Skipped while that row is loading, or when it was
 * fetched in the last 5 minutes; a row that failed isn't retried within that time either.
 */
export const loadProjectRowExtras = createAsyncThunk<RowExtrasEntry, ProjectSummary, ThunkConfig>(
  "projectConfiguration/loadRowExtras",
  async (project) => {
    const extras = await fetchProjectRowExtras(project.id).catch(() => null);
    return { extras, fetchedAt: Date.now() };
  },
  {
    condition: (project, { getState }) => {
      const { rowExtrasById, rowExtrasLoadingIds } = (getState() as RootState).projectConfiguration;
      const entry = rowExtrasById[project.id];
      const isFresh = entry !== undefined && Date.now() - entry.fetchedAt < ROW_EXTRAS_REUSE_MS;
      return !isFresh && !rowExtrasLoadingIds.includes(project.id);
    },
  },
);

export const loadProjectSummaries = createAsyncThunk<ProjectSummary[], void, ThunkConfig>(
  "projectConfiguration/loadList",
  async (_, { rejectWithValue }) => {
    try {
      return await fetchProjectSummaries();
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "projectConfiguration/loadList"));
    }
  },
);

export const loadProjectDetail = createAsyncThunk<ProjectDetail, string, ThunkConfig>(
  "projectConfiguration/loadDetail",
  async (projectId, { rejectWithValue }) => {
    try {
      return await fetchProjectDetail(projectId);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "projectConfiguration/loadDetail"));
    }
  },
  {
    condition: unlessRecentlyReceived("projectConfiguration", (state, id) =>
      selectProjectDetail(state, id),
    ),
  },
);

export const loadProjectFormOptions = createAsyncThunk<ProjectFormOptions, void, ThunkConfig>(
  "projectConfiguration/loadFormOptions",
  async (_, { rejectWithValue }) => {
    try {
      return await fetchProjectFormOptions();
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "projectConfiguration/loadFormOptions"));
    }
  },
);

export const addProject = createAsyncThunk<ProjectDetail, CreateProjectFormValues, ThunkConfig>(
  "projectConfiguration/create",
  async (formValues, { rejectWithValue }) => {
    try {
      return await createProject(formValues);
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "projectConfiguration/create"));
    }
  },
);

export const saveProjectUpdate = createAsyncThunk<
  ProjectDetail,
  { projectId: string; update: ProjectUpdate },
  ThunkConfig
>("projectConfiguration/update", async ({ projectId, update }, { getState, rejectWithValue }) => {
  try {
    // Detail updates resend unchanged fields, so they start from the current project.
    const project =
      (getState() as RootState).projectConfiguration.detailsById[projectId] ??
      (await fetchProjectDetail(projectId));
    return await updateProject(project, update);
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "projectConfiguration/update"));
  }
});

function toSummary(detail: ProjectDetail): ProjectSummary {
  const {
    id,
    name,
    configVersion,
    tenantName,
    domainName,
    projectManagerName,
    status,
    workflowIds,
    workflowNames,
    roleCounts,
  } = detail;
  return {
    id,
    name,
    configVersion,
    tenantName,
    domainName,
    projectManagerName,
    status,
    workflowIds,
    workflowNames,
    roleCounts,
  };
}

function upsertDetail(state: ProjectConfigurationState, detail: ProjectDetail): void {
  state.detailsById[detail.id] = detail;
  // Members or workflows may have changed: the list re-reads this row on its next visit.
  delete state.rowExtrasById[detail.id];
  state.detailStatusById[detail.id] = "succeeded";
  delete state.detailErrorById[detail.id];
  const existingIndex = state.summaries.findIndex((summary) => summary.id === detail.id);
  if (existingIndex === -1) {
    state.summaries.push(toSummary(detail));
  } else {
    state.summaries[existingIndex] = toSummary(detail);
  }
}

export const removeProject = createAsyncThunk<string, string, ThunkConfig>(
  "projectConfiguration/remove",
  async (projectId, { rejectWithValue }) => {
    try {
      await deleteProject(projectId);
      return projectId;
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "projectConfiguration/remove"));
    }
  },
);

const projectConfigurationSlice = createSlice({
  name: "projectConfiguration",
  initialState,
  reducers: {},
  extraReducers: (builder) => {
    builder
      .addCase(loadProjectSummaries.pending, (state) => {
        state.listStatus = "loading";
        state.listError = null;
      })
      .addCase(loadProjectSummaries.fulfilled, (state, action) => {
        state.listStatus = "succeeded";
        state.summaries = action.payload;
      })
      .addCase(loadProjectSummaries.rejected, (state, action) => {
        state.listStatus = "failed";
        state.listError = action.payload ?? null;
      })
      .addCase(loadProjectDetail.pending, (state, action) => {
        state.detailStatusById[action.meta.arg] = "loading";
      })
      .addCase(loadProjectDetail.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(loadProjectDetail.rejected, (state, action) => {
        state.detailStatusById[action.meta.arg] = "failed";
        if (action.payload) state.detailErrorById[action.meta.arg] = action.payload;
      })
      .addCase(loadProjectFormOptions.pending, (state) => {
        state.formOptionsStatus = "loading";
      })
      .addCase(loadProjectFormOptions.fulfilled, (state, action) => {
        state.formOptionsStatus = "succeeded";
        state.formOptions = action.payload;
      })
      .addCase(loadProjectFormOptions.rejected, (state) => {
        state.formOptionsStatus = "failed";
      })
      .addCase(loadProjectUsers.pending, (state) => {
        state.usersStatus = "loading";
        state.usersError = null;
      })
      .addCase(loadProjectUsers.fulfilled, (state, action) => {
        state.usersStatus = "succeeded";
        state.users = action.payload;
      })
      .addCase(loadProjectUsers.rejected, (state, action) => {
        state.usersStatus = "failed";
        state.usersError = action.payload ?? null;
      })
      .addCase(loadFunctionalRoles.pending, (state) => {
        state.functionalRolesStatus = "loading";
        state.functionalRolesError = null;
      })
      .addCase(loadFunctionalRoles.fulfilled, (state, action) => {
        state.functionalRolesStatus = "succeeded";
        state.functionalRoles = action.payload;
      })
      .addCase(loadFunctionalRoles.rejected, (state, action) => {
        state.functionalRolesStatus = "failed";
        state.functionalRolesError = action.payload ?? null;
      })
      .addCase(loadProjectRowExtras.pending, (state, action) => {
        state.rowExtrasLoadingIds.push(action.meta.arg.id);
      })
      .addCase(loadProjectRowExtras.fulfilled, (state, action) => {
        const projectId = action.meta.arg.id;
        state.rowExtrasById[projectId] = action.payload;
        state.rowExtrasLoadingIds = state.rowExtrasLoadingIds.filter((id) => id !== projectId);
      })
      .addCase(addProject.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(saveProjectUpdate.fulfilled, (state, action) => upsertDetail(state, action.payload))
      .addCase(removeProject.fulfilled, (state, action) => {
        const projectId = action.payload;
        state.summaries = state.summaries.filter((summary) => summary.id !== projectId);
        delete state.detailsById[projectId];
        delete state.detailStatusById[projectId];
        delete state.rowExtrasById[projectId];
      });
  },
});

export const projectConfigurationReducer = projectConfigurationSlice.reducer;

export const selectProjectSummaries = (state: RootState) => state.projectConfiguration.summaries;
export const selectProjectListStatus = (state: RootState) => state.projectConfiguration.listStatus;
export const selectProjectListError = (state: RootState) => state.projectConfiguration.listError;
export const selectProjectDetail = (state: RootState, projectId: string) =>
  state.projectConfiguration.detailsById[projectId] ?? null;
export const selectProjectDetailStatus = (state: RootState, projectId: string) =>
  state.projectConfiguration.detailStatusById[projectId] ?? "idle";
export const selectProjectDetailError = (state: RootState, projectId: string) =>
  state.projectConfiguration.detailErrorById[projectId] ?? null;
export const selectProjectFormOptions = (state: RootState) =>
  state.projectConfiguration.formOptions;
export const selectProjectFormOptionsStatus = (state: RootState) =>
  state.projectConfiguration.formOptionsStatus;

export const selectProjectUsers = (state: RootState) => state.projectConfiguration.users;
export const selectProjectUsersStatus = (state: RootState) =>
  state.projectConfiguration.usersStatus;
export const selectProjectUsersError = (state: RootState) => state.projectConfiguration.usersError;
export const selectProjectRowExtrasById = (state: RootState) =>
  state.projectConfiguration.rowExtrasById;
export const selectFunctionalRoles = (state: RootState) =>
  state.projectConfiguration.functionalRoles;
export const selectFunctionalRolesStatus = (state: RootState) =>
  state.projectConfiguration.functionalRolesStatus;
export const selectFunctionalRolesError = (state: RootState) =>
  state.projectConfiguration.functionalRolesError;
