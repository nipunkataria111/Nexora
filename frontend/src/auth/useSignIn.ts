import { useState } from "react";
import { reportError, toAppError } from "../errors";
import { useAppDispatch } from "../store/hooks";
import { isObject } from "../utils/guards";
import { authConfig } from "./authConfig";
import { loadSession } from "./authSlice";
import { getIdentityProvider } from "./identityProvider";

/** Copy for the MSAL failures a user can act on; everything else gets a generic message. */
const SIGN_IN_ERROR_MESSAGES: Record<string, string> = {
  popup_window_error:
    "Your browser blocked the sign-in pop-up. Allow pop-ups for this site and try again.",
  empty_window_error:
    "Your browser blocked the sign-in pop-up. Allow pop-ups for this site and try again.",
  timed_out: "Sign-in took too long. Please try again.",
  interaction_in_progress: "A sign-in is already in progress in another window.",
};

function readSignInFailure(signInError: unknown): { errorCode: string; detail: string } {
  if (!isObject(signInError)) return { errorCode: "", detail: "" };
  const errorCode = typeof signInError.errorCode === "string" ? signInError.errorCode : "";
  const errorMessage = typeof signInError.errorMessage === "string" ? signInError.errorMessage : "";
  // Entra rejections carry an AADSTS code that identifies the misconfiguration.
  const aadstsCode = /AADSTS\d+/.exec(errorMessage)?.[0] ?? "";
  return { errorCode, detail: aadstsCode || errorCode };
}

/** Starts sign-in: an Entra ID popup, or (mock mode) a fresh session request. */
export function useSignIn() {
  const dispatch = useAppDispatch();
  const [isSigningIn, setIsSigningIn] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  async function signIn() {
    setErrorMessage(null);
    if (authConfig.mode === "mock") {
      void dispatch(loadSession());
      return;
    }
    setIsSigningIn(true);
    try {
      const identityProvider = await getIdentityProvider();
      await identityProvider.signIn();
      await dispatch(loadSession());
    } catch (signInError) {
      const { errorCode, detail } = readSignInFailure(signInError);
      if (errorCode !== "user_cancelled") {
        reportError(toAppError(signInError), { action: "auth/signIn", errorCode, detail });
        setErrorMessage(
          SIGN_IN_ERROR_MESSAGES[errorCode] ??
            `We couldn't sign you in with Microsoft${detail ? ` (${detail})` : ""}. Please try again.`,
        );
      }
    } finally {
      setIsSigningIn(false);
    }
  }

  return { signIn: () => void signIn(), isSigningIn, errorMessage };
}
