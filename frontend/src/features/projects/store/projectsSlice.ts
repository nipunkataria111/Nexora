import {
  createAsyncThunk,
  createSelector,
  createSlice,
  type PayloadAction,
} from "@reduxjs/toolkit";
import type { AppDispatch, RootState } from "../../../store/store";
import { toRejectedValue, type RequestStatus, type ThunkConfig } from "../../../store/thunkHelpers";
import { readStoredActiveProjectId, storeActiveProjectId } from "../activeProjectStorage";
import { fetchProjects } from "../api/projectsApi";
import type { ProjectSummary } from "../types";

interface ProjectsState {
  projects: ProjectSummary[];
  listStatus: RequestStatus;
  activeProjectId: string | null;
}

const initialState: ProjectsState = { projects: [], listStatus: "idle", activeProjectId: null };

export const loadProjects = createAsyncThunk<
  { projects: ProjectSummary[]; storedActiveProjectId: string | null },
  void,
  ThunkConfig
>("projects/loadList", async (_, { rejectWithValue }) => {
  try {
    return { projects: await fetchProjects(), storedActiveProjectId: readStoredActiveProjectId() };
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "projects/loadList"));
  }
});

const projectsSlice = createSlice({
  name: "projects",
  initialState,
  reducers: {
    activeProjectChanged: (state, action: PayloadAction<string>) => {
      state.activeProjectId = action.payload;
    },
    /** A project was created or renamed: the switcher updates without refetching every page. */
    projectSaved: (state, action: PayloadAction<ProjectSummary>) => {
      const existingIndex = state.projects.findIndex((project) => project.id === action.payload.id);
      if (existingIndex === -1) state.projects.push(action.payload);
      else state.projects[existingIndex] = action.payload;
    },
    /** A project was deleted: it leaves the switcher, and another one becomes active if needed. */
    projectRemoved: (state, action: PayloadAction<string>) => {
      state.projects = state.projects.filter((project) => project.id !== action.payload);
      if (state.activeProjectId === action.payload) {
        state.activeProjectId = state.projects[0]?.id ?? null;
      }
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(loadProjects.pending, (state) => {
        state.listStatus = "loading";
      })
      .addCase(loadProjects.fulfilled, (state, action) => {
        state.listStatus = "succeeded";
        const { projects, storedActiveProjectId } = action.payload;
        state.projects = projects;
        // The active project must always be in the backend-filtered assignment list.
        const storedProject = projects.find((project) => project.id === storedActiveProjectId);
        const currentProject = projects.find((project) => project.id === state.activeProjectId);
        state.activeProjectId = currentProject?.id ?? storedProject?.id ?? projects[0]?.id ?? null;
      })
      .addCase(loadProjects.rejected, (state) => {
        state.listStatus = "failed";
      });
  },
});

export const { activeProjectChanged, projectRemoved, projectSaved } = projectsSlice.actions;

/** Switches the active project and remembers it for the next reload. */
export function switchActiveProject(projectId: string) {
  return (dispatch: AppDispatch) => {
    storeActiveProjectId(projectId);
    dispatch(activeProjectChanged(projectId));
  };
}
export const projectsReducer = projectsSlice.reducer;

export const selectProjects = createSelector(
  [
    (state: RootState) => state.projects.projects,
    (state: RootState) => state.authorization.accessTestProfile,
  ],
  (projects, profile) =>
    profile?.kind === "project-role"
      ? projects.filter((project) => project.id === profile.projectId)
      : projects,
);
export const selectProjectListStatus = (state: RootState) => state.projects.listStatus;
export const selectActiveProjectId = (state: RootState) => state.projects.activeProjectId;
export const selectActiveProject = (state: RootState) =>
  selectProjects(state).find((project) => project.id === state.projects.activeProjectId) ?? null;
