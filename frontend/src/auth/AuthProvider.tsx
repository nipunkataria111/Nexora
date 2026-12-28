import { useEffect, type ReactNode } from "react";
import { setAccessTokenProvider, setUnauthorizedHandler } from "../api/apiClient";
import { clearRagApiKey } from "../api/ragApiKey";
import { useAppDispatch } from "../store/hooks";
import { authConfig } from "./authConfig";
import { loadSession, sessionExpired } from "./authSlice";
import { getIdentityProvider } from "./identityProvider";
import { stopAllWorkflowHubConnections } from "../features/aiWorkspace/liveActivity/signalRRunEventSource";

interface AuthProviderProps {
  children: ReactNode;
}

export function AuthProvider({ children }: AuthProviderProps) {
  const dispatch = useAppDispatch();

  useEffect(() => {
    let isHandlingUnauthorized = false;
    setUnauthorizedHandler(() => {
      clearRagApiKey();
      if (isHandlingUnauthorized) return;
      isHandlingUnauthorized = true;
      void getIdentityProvider()
        .then((identityProvider) => identityProvider.forgetCredentials())
        .catch(() => undefined)
        .finally(() => {
          stopAllWorkflowHubConnections();
          dispatch(sessionExpired());
          isHandlingUnauthorized = false;
        });
    });
    if (authConfig.mode !== "mock") {
      setAccessTokenProvider(async () => (await getIdentityProvider()).getAccessToken());
    }
    void dispatch(loadSession());
    return () => {
      setUnauthorizedHandler(null);
      setAccessTokenProvider(null);
    };
  }, [dispatch]);

  return children;
}
