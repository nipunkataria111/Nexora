import { createAsyncThunk, createSlice } from "@reduxjs/toolkit";
import { reportError, toAppError } from "../errors";
import { AccountNotApprovedError, fetchSession, type LoadedSession } from "./authApi";
import { getIdentityProvider } from "./identityProvider";
import type { SessionStatus, SessionUser } from "./types";

interface AuthState {
  status: SessionStatus;
  user: SessionUser | null;
  /** Backend explanation shown on the sign-in page when the account isn't approved. */
  approvalMessage: string | null;
  /** Why the session couldn't be checked, when status is "unavailable". */
  unavailableMessage: string | null;
  /** Previous identity retained only during reauthentication after an expiry. */
  expiredUserId: string | null;
}

const initialState: AuthState = {
  status: "idle",
  user: null,
  approvalMessage: null,
  unavailableMessage: null,
  expiredUserId: null,
};

type SessionRejection =
  | { reason: "unauthenticated" }
  | { reason: "not_approved"; message: string }
  | { reason: "unavailable"; message: string };

export const loadSession = createAsyncThunk<LoadedSession, void, { rejectValue: SessionRejection }>(
  "auth/loadSession",
  async (_, { rejectWithValue }) => {
    try {
      const identityProvider = await getIdentityProvider();
      const identity = await identityProvider.restoreIdentity();
      if (!identity) return rejectWithValue({ reason: "unauthenticated" });
      return await fetchSession(identity);
    } catch (sessionError) {
      if (sessionError instanceof AccountNotApprovedError) {
        return rejectWithValue({ reason: "not_approved", message: sessionError.approvalMessage });
      }
      const appError = toAppError(sessionError);
      if (appError.code === "UNAUTHORIZED") return rejectWithValue({ reason: "unauthenticated" });
      // Anything else (network, server, a bad response) says nothing about the sign-in itself,
      // so the user is offered a retry instead of being sent to the sign-in page.
      reportError(appError, { action: "auth/loadSession" });
      return rejectWithValue({ reason: "unavailable", message: appError.message });
    }
  },
);

const authSlice = createSlice({
  name: "auth",
  initialState,
  reducers: {
    /** Clears the session; the root reducer also resets every other slice on this action. */
    sessionCleared: () => ({ ...initialState, status: "unauthenticated" as const }),
    /** Expires authentication while keeping current workspace drafts and feature state in memory. */
    sessionExpired: (state) => ({
      ...initialState,
      status: "unauthenticated" as const,
      expiredUserId: state.expiredUserId ?? state.user?.id ?? null,
    }),
  },
  extraReducers: (builder) => {
    builder
      .addCase(loadSession.pending, (state) => {
        state.status = "loading";
      })
      .addCase(loadSession.fulfilled, (state, action) => {
        state.status = "authenticated";
        state.user = action.payload.user;
        state.approvalMessage = null;
        state.expiredUserId = null;
      })
      .addCase(loadSession.rejected, (state, action) => {
        state.user = null;
        state.unavailableMessage = null;
        if (action.payload?.reason === "not_approved") {
          state.status = "not_approved";
          state.approvalMessage = action.payload.message;
        } else if (action.payload?.reason === "unavailable") {
          state.status = "unavailable";
          state.unavailableMessage = action.payload.message;
        } else {
          state.status = "unauthenticated";
          state.approvalMessage = null;
        }
      });
  },
});

export const { sessionCleared, sessionExpired } = authSlice.actions;
export const authReducer = authSlice.reducer;
