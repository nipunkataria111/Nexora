import { useState } from "react";
import { apiRequest } from "../api/apiClient";
import { useAppDispatch } from "../store/hooks";
import { asString, isObject } from "../utils/guards";
import { loadSession } from "./authSlice";
import { acceptPastedToken } from "./tokenIdentityProvider";

const UNAVAILABLE_MESSAGE =
  "The demo sign-in isn't available. Check that the API is running with AUTH_MODE=local-dev.";

/** Demo mode: asks the local backend for the demo user's token, then loads the session with it. */
export function useDemoSignIn() {
  const dispatch = useAppDispatch();
  const [isSigningIn, setIsSigningIn] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  async function signIn() {
    setErrorMessage(null);
    setIsSigningIn(true);
    try {
      const payload = await apiRequest("/auth/demo-login", { method: "POST" });
      acceptPastedToken(isObject(payload) ? asString(payload.accessToken) : "");
      await dispatch(loadSession());
    } catch {
      setErrorMessage(UNAVAILABLE_MESSAGE);
    } finally {
      setIsSigningIn(false);
    }
  }

  return { signIn: () => void signIn(), isSigningIn, errorMessage };
}
