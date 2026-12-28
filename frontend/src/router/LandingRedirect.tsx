import { Navigate } from "react-router";
import { AccessDenied, useAuthorization } from "../authorization";
import { StatusMessage } from "../components/StatusMessage";
import { NAVIGATION_ITEMS } from "../layouts/AppShell/navigation";
import { useLandingPath } from "../layouts/AppShell/useVisibleNavigation";

/** "/" and unknown URLs: send the user to a screen they may open, or say they have none. */
export function LandingRedirect() {
  const landingPath = useLandingPath();
  const { check } = useAuthorization();
  // A screen whose answer the backend hasn't given yet might be the right one: wait instead of landing on the first answered one.
  const isStillAsking = NAVIGATION_ITEMS.some(
    (item) => !item.hiddenFromSidebar && check(item.access) === "pending",
  );
  if (isStillAsking) return <StatusMessage tone="loading" message="Checking your access…" />;
  if (landingPath) return <Navigate to={landingPath} replace />;
  return (
    <AccessDenied
      title="No screens are available to your account"
      message="Ask an administrator to grant you access."
    />
  );
}
