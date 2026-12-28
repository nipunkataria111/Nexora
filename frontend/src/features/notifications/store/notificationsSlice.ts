import { createSlice, nanoid, type PayloadAction } from "@reduxjs/toolkit";
import type { ToastTone } from "../../../components/Toast";

export interface ToastNotification {
  id: string;
  message: string;
  tone: ToastTone;
}

interface NotificationsState {
  toasts: ToastNotification[];
}

const initialState: NotificationsState = { toasts: [] };

const notificationsSlice = createSlice({
  name: "notifications",
  initialState,
  reducers: {
    toastShown: {
      reducer: (state, action: PayloadAction<ToastNotification>) => {
        state.toasts.push(action.payload);
      },
      prepare: (message: string, tone: ToastTone) => ({ payload: { id: nanoid(), message, tone } }),
    },
    toastDismissed: (state, action: PayloadAction<string>) => {
      state.toasts = state.toasts.filter((toast) => toast.id !== action.payload);
    },
  },
});

export const { toastShown, toastDismissed } = notificationsSlice.actions;
export const notificationsReducer = notificationsSlice.reducer;
