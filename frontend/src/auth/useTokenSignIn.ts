import { useState } from "react";
import { useAppDispatch } from "../store/hooks";
import { loadSession } from "./authSlice";
import { acceptPastedToken, InvalidTokenError } from "./tokenIdentityProvider";

/** Token mode: validates the pasted token, then loads the session with it. */
export function useTokenSignIn() {
  const dispatch = useAppDispatch();
  const [tokenInput, setTokenInput] = useState("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [isSigningIn, setIsSigningIn] = useState(false);

  async function signIn() {
    setErrorMessage(null);
    try {
      acceptPastedToken(tokenInput);
    } catch (tokenError) {
      setErrorMessage(
        tokenError instanceof InvalidTokenError
          ? tokenError.message
          : "We couldn't read that token.",
      );
      return;
    }
    setIsSigningIn(true);
    const sessionResult = await dispatch(loadSession());
    setIsSigningIn(false);
    if (
      loadSession.rejected.match(sessionResult) &&
      sessionResult.payload?.reason !== "not_approved"
    ) {
      setErrorMessage("The backend didn't accept this token. Get a new one and try again.");
    }
  }

  return {
    tokenInput,
    setTokenInput,
    errorMessage,
    isSigningIn,
    signIn: () => void signIn(),
  };
}
