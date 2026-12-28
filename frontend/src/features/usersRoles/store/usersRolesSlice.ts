import { createAsyncThunk, createSlice } from "@reduxjs/toolkit";
import { loadAuthorization } from "../../../authorization/authorizationSlice";
import type { SerializedAppError } from "../../../errors";
import type { RootState } from "../../../store/store";
import { toRejectedValue, type RequestStatus, type ThunkConfig } from "../../../store/thunkHelpers";
import { fetchPermissions } from "../api/permissionsApi";
import { createRole, deleteRole, fetchRoles, updateRole } from "../api/rolesApi";
import { applyUserStatusChange, fetchApplicationUsers } from "../api/usersApi";
import type {
  ApplicationUserRecord,
  Permission,
  Role,
  RoleFormValues,
  UserStatusChange,
} from "../types";

interface Resource<TItem> {
  items: TItem[];
  status: RequestStatus;
  error: SerializedAppError | null;
}

function emptyResource<TItem>(): Resource<TItem> {
  return { items: [], status: "idle", error: null };
}

interface UsersRolesState {
  users: Resource<ApplicationUserRecord>;
  roles: Resource<Role>;
  permissions: Resource<Permission>;
}

const initialState: UsersRolesState = {
  users: emptyResource(),
  roles: emptyResource(),
  permissions: emptyResource(),
};

type ResourceName = keyof UsersRolesState;

/** A load already in flight answers every caller, so tabs and dialogs can all ask freely. */
function unlessLoading(resourceName: ResourceName) {
  return (_: void, { getState }: { getState: () => unknown }) =>
    (getState() as RootState).usersRoles[resourceName].status !== "loading";
}

export const loadUsers = createAsyncThunk<ApplicationUserRecord[], void, ThunkConfig>(
  "usersRoles/loadUsers",
  async (_, { rejectWithValue }) => {
    try {
      return await fetchApplicationUsers();
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "usersRoles/loadUsers"));
    }
  },
  { condition: unlessLoading("users") },
);

export const loadRoles = createAsyncThunk<Role[], void, ThunkConfig>(
  "usersRoles/loadRoles",
  async (_, { rejectWithValue }) => {
    try {
      return await fetchRoles();
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "usersRoles/loadRoles"));
    }
  },
  { condition: unlessLoading("roles") },
);

export const loadPermissions = createAsyncThunk<Permission[], void, ThunkConfig>(
  "usersRoles/loadPermissions",
  async (_, { rejectWithValue }) => {
    try {
      return await fetchPermissions();
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "usersRoles/loadPermissions"));
    }
  },
  { condition: unlessLoading("permissions") },
);

interface ChangeUserStatusArgs {
  subject: string;
  change: UserStatusChange;
}

/** Approve, reject, disable or enable a user; answers the updated user. */
export const changeUserStatus = createAsyncThunk<
  ApplicationUserRecord,
  ChangeUserStatusArgs,
  ThunkConfig
>("usersRoles/changeUserStatus", async ({ subject, change }, { rejectWithValue }) => {
  try {
    return await applyUserStatusChange(subject, change);
  } catch (thrownError) {
    return rejectWithValue(toRejectedValue(thrownError, "usersRoles/changeUserStatus"));
  }
});

/**
 * A role's name or permissions changed, or it was deleted. Users show role names (when the user
 * list has been opened) and the signed-in user's own access may depend on the role, so both
 * are refreshed.
 */
function refreshDependents(
  dispatch: (
    action: ReturnType<typeof loadUsers> | ReturnType<typeof loadAuthorization>,
  ) => unknown,
  state: RootState,
): void {
  void dispatch(loadAuthorization());
  if (state.usersRoles.users.status !== "idle") void dispatch(loadUsers());
}

interface SaveRoleArgs {
  roleId: string | null;
  formValues: RoleFormValues;
}

export const saveRole = createAsyncThunk<Role, SaveRoleArgs, ThunkConfig>(
  "usersRoles/saveRole",
  async ({ roleId, formValues }, { dispatch, getState, rejectWithValue }) => {
    try {
      const savedRole = roleId
        ? await updateRole(roleId, formValues)
        : await createRole(formValues);
      refreshDependents(dispatch, getState() as RootState);
      return savedRole;
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "usersRoles/saveRole"));
    }
  },
);

export const removeRole = createAsyncThunk<string, string, ThunkConfig>(
  "usersRoles/removeRole",
  async (roleId, { dispatch, getState, rejectWithValue }) => {
    try {
      await deleteRole(roleId);
      refreshDependents(dispatch, getState() as RootState);
      return roleId;
    } catch (thrownError) {
      return rejectWithValue(toRejectedValue(thrownError, "usersRoles/removeRole"));
    }
  },
);

function applyLoad<TItem>(
  resource: Resource<TItem>,
  action: {
    type: "pending" | "fulfilled" | "rejected";
    items?: TItem[];
    error?: SerializedAppError;
  },
) {
  if (action.type === "pending") {
    resource.status = "loading";
    resource.error = null;
  } else if (action.type === "fulfilled") {
    resource.status = "succeeded";
    resource.items = action.items ?? [];
  } else {
    resource.status = "failed";
    resource.error = action.error ?? null;
  }
}

const usersRolesSlice = createSlice({
  name: "usersRoles",
  initialState,
  reducers: {},
  extraReducers: (builder) => {
    builder
      .addCase(loadUsers.pending, (state) => applyLoad(state.users, { type: "pending" }))
      .addCase(loadUsers.fulfilled, (state, action) =>
        applyLoad(state.users, { type: "fulfilled", items: action.payload }),
      )
      .addCase(loadUsers.rejected, (state, action) =>
        applyLoad(state.users, { type: "rejected", error: action.payload }),
      )
      .addCase(loadRoles.pending, (state) => applyLoad(state.roles, { type: "pending" }))
      .addCase(loadRoles.fulfilled, (state, action) =>
        applyLoad(state.roles, { type: "fulfilled", items: action.payload }),
      )
      .addCase(loadRoles.rejected, (state, action) =>
        applyLoad(state.roles, { type: "rejected", error: action.payload }),
      )
      .addCase(loadPermissions.pending, (state) =>
        applyLoad(state.permissions, { type: "pending" }),
      )
      .addCase(loadPermissions.fulfilled, (state, action) =>
        applyLoad(state.permissions, { type: "fulfilled", items: action.payload }),
      )
      .addCase(loadPermissions.rejected, (state, action) =>
        applyLoad(state.permissions, { type: "rejected", error: action.payload }),
      )
      .addCase(changeUserStatus.fulfilled, (state, action) => {
        const index = state.users.items.findIndex(
          (user) => user.subject === action.payload.subject,
        );
        if (index === -1) state.users.items.push(action.payload);
        else state.users.items[index] = action.payload;
      })
      .addCase(saveRole.fulfilled, (state, action) => {
        const index = state.roles.items.findIndex((role) => role.id === action.payload.id);
        if (index === -1) state.roles.items.push(action.payload);
        else state.roles.items[index] = action.payload;
      })
      .addCase(removeRole.fulfilled, (state, action) => {
        state.roles.items = state.roles.items.filter((role) => role.id !== action.payload);
      });
  },
});

export const usersRolesReducer = usersRolesSlice.reducer;

export const selectUsers = (state: RootState) => state.usersRoles.users;
export const selectRoles = (state: RootState) => state.usersRoles.roles;
export const selectPermissions = (state: RootState) => state.usersRoles.permissions;
export const selectRoleById = (state: RootState, roleId: string) =>
  state.usersRoles.roles.items.find((role) => role.id === roleId) ?? null;
