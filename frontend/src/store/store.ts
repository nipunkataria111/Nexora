import { configureStore } from "@reduxjs/toolkit";
import { createRecentDetails } from "./recentDetails";
import { rootReducer } from "./rootReducer";

export function createAppStore() {
  const recentDetails = createRecentDetails();
  return configureStore({
    reducer: rootReducer,
    middleware: (getDefaultMiddleware) =>
      getDefaultMiddleware({ thunk: { extraArgument: { recentDetails } } }).concat(
        recentDetails.middleware,
      ),
    devTools: import.meta.env.DEV,
  });
}

export const store = createAppStore();

export type AppStore = ReturnType<typeof createAppStore>;
export type RootState = ReturnType<AppStore["getState"]>;
export type AppDispatch = AppStore["dispatch"];
