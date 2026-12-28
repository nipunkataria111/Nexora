import { useEffect, useRef } from "react";
import { useSearchParams } from "react-router";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { useProjectScope } from "../../projects";
import { checkIntegration, loadIntegrations } from "../store/integrationsSlice";
import { describeTest } from "./useIntegrationOperations";

/** What the server's stable codes mean to the person who just came back from Microsoft. */
const SIGN_IN_FAILURES: Record<string, string> = {
  denied: "The Microsoft sign-in was cancelled.",
  expired: "The sign-in took too long or was already used. Try again.",
  wrong_account:
    "You signed in with a different Microsoft account from the one you use for NEXORA. Sign in again with your own account.",
  consent_required:
    "Your organisation hasn't approved this app's access yet. Ask your Microsoft Entra administrator to grant consent.",
  invalid_scope:
    "Microsoft doesn't recognise a scope this integration asks for. Ask an administrator to check its scopes.",
  app_misconfigured:
    "NEXORA's Microsoft app registration isn't set up correctly. Contact your administrator.",
  no_refresh_token:
    "Microsoft didn't allow continued access, so runs couldn't use your account. Contact your administrator.",
  integration_changed: "The integration changed while you were signing in. Try again.",
  not_a_member: "Only active members of this project can connect an account.",
  not_configured: "Microsoft sign-in isn't configured in this deployment.",
};
const GENERIC_FAILURE = "The Microsoft sign-in didn't complete. Try again.";

/**
 * Microsoft sends the browser back to the Integrations page with `?oauth=connected|error`. The outcome is shown once, the
 * connection is tested with the new sign-in, and the address is cleaned so a reload doesn't repeat it.
 */
export function useMicrosoftSignInReturn() {
  const dispatch = useAppDispatch();
  const { projectId, isResolving } = useProjectScope();
  const [searchParams, setSearchParams] = useSearchParams();
  const handled = useRef(false);
  const outcome = searchParams.get("oauth");
  const integrationId = searchParams.get("integration") ?? "";
  const code = searchParams.get("code") ?? "";

  useEffect(() => {
    if (!outcome || handled.current || isResolving || !projectId) return;
    handled.current = true;
    setSearchParams(integrationId ? { integration: integrationId } : {}, { replace: true });
    if (outcome !== "connected" || !integrationId) {
      dispatch(toastShown(SIGN_IN_FAILURES[code] ?? GENERIC_FAILURE, "error"));
      return;
    }
    dispatch(toastShown("Your Microsoft account is connected. Testing the connection…", "success"));
    void dispatch(checkIntegration(integrationId))
      .unwrap()
      .then(({ result }) =>
        dispatch(toastShown(describeTest(result), result.ok ? "success" : "error")),
      )
      .catch(() => void dispatch(loadIntegrations()));
  }, [outcome, integrationId, code, isResolving, projectId, dispatch, setSearchParams]);
}
