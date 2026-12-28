import { createAsyncThunk, createSlice, type PayloadAction } from "@reduxjs/toolkit";
import type { AppDispatch } from "../store/store";
import { loadSession } from "../auth/authSlice";
import type { SerializedAppError } from "../errors";
import type { RootState } from "../store/store";
import { toRejectedValue, type ThunkConfig } from "../store/thunkHelpers";
import { fetchCapabilities } from "./capabilitiesApi";
import type { AuthorizationStatus, Capabilities, ProjectCapabilities } from "./types";
import {
  readAccessTestProfile,
  storeAccessTestProfile,
  type AccessTestProfile,
} from "./accessTestProfile";

interface AuthorizationState {
  status: AuthorizationStatus;
  platform: Capabilities;
  projects: Record<string, ProjectCapabilities>;
  implicitProject: Capabilities;
  error: SerializedAppError | null;
  accessTestProfile: AccessTestProfile | null;
}

const initialState: AuthorizationState = {
  status: "idle",
  platform: {},
  projects: {},
  implicitProject: {},
  error: null,
  accessTestProfile: readAccessTestProfile(),
};

interface LoadArgs {
  /** The project to ask about. Default: the active project. */
  projectId?: string | null;
}
interface Loaded {
  platform: Capabilities;
  projectId: string | null;
  project: Capabilities | null;
  implicitProject?: Capabilities;
}

/**
 * Asks the backend what the signed-in user may do, in general and in a project. Run after sign-in, when the active project changes, and
 * again whenever access may have changed (roles assigned or removed, a role's permissions edited, the backend refused something).
 */
export const loadAuthorization = createAsyncThunk<Loaded, LoadArgs | void, ThunkConfig>(
  "authorization/load",
  async (args, { getState, rejectWithValue }) => {
    try {
      const projectId =
        (args && args.projectId) || (getState() as RootState).projects.activeProjectId;
      const loaded = await fetchCapabilities(projectId);
      const { platform, project, implicitProject } = loaded;
      return { platform, projectId: projectId ?? null, project, implicitProject };
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "authorization/load"));
    }
  },
);

const authorizationSlice = createSlice({
  name: "authorization",
  initialState,
  reducers: {
    accessTestProfileSelected: (state, action: PayloadAction<AccessTestProfile>) => {
      state.accessTestProfile = action.payload;
    },
  },
  extraReducers: (builder) => {
    builder
      // A new sign-in starts from nothing: the app then asks what this user may do.
      .addCase(loadSession.fulfilled, (state) => {
        state.status = "idle";
        state.platform = {};
        state.projects = {};
        state.implicitProject = {};
        state.error = null;
      })
      .addCase(loadAuthorization.pending, (state, action) => {
        // A background refresh keeps the last answer on screen instead of blocking the app.
        if (state.status !== "ready") state.status = "loading";
        const projectId = (action.meta.arg && action.meta.arg.projectId) || null;
        if (projectId && !state.projects[projectId])
          state.projects[projectId] = { status: "loading", actions: {} };
        state.error = null;
      })
      .addCase(loadAuthorization.fulfilled, (state, action) => {
        state.status = "ready";
        state.platform = action.payload.platform;
        state.implicitProject = action.payload.implicitProject ?? {};
        const { projectId, project } = action.payload;
        // Keep only the latest project's answer: after a change, an older cached one could be stale (it is re-asked on switching back).
        if (projectId && project)
          state.projects = { [projectId]: { status: "ready", actions: project } };
      })
      .addCase(loadAuthorization.rejected, (state, action) => {
        // Default-deny: a failed check never keeps (or grants) elevated access.
        state.status = "unavailable";
        state.platform = {};
        state.projects = {};
        state.implicitProject = {};
        state.error = action.payload ?? null;
      });
  },
});

export const authorizationReducer = authorizationSlice.reducer;
const { accessTestProfileSelected: setAccessTestProfile } = authorizationSlice.actions;
export function accessTestProfileSelected(profile: AccessTestProfile) {
  return (dispatch: AppDispatch) => {
    storeAccessTestProfile(profile);
    dispatch(setAccessTestProfile(profile));
  };
}

export const selectAuthorization = (state: RootState): AuthorizationState => state.authorization;
