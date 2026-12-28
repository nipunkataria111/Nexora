import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { apiConfig } from "./api/apiConfig";
import { App } from "./App";
import { authConfig } from "./auth/authConfig";
import { getIdentityProvider } from "./auth/identityProvider";
import { registerDefaultDocumentServices } from "./features/aiWorkspace/documents/documentServices";
import { createJournalRunEventSource } from "./features/aiWorkspace/liveActivity/journalRunEventSource";
import { registerRunEventSource } from "./features/aiWorkspace/liveActivity/runEventSource";
import "./styles/global.scss";

async function startMockApiIfEnabled(): Promise<void> {
  if (!apiConfig.isMockApiEnabled) return;
  const { startMockServiceWorker } = await import("./test/mocks/browser");
  await startMockServiceWorker();
}

/**
 * True inside the Entra sign-in popup or silent-SSO frame once Microsoft redirects back.
 * Detected from the URL alone: Microsoft's COOP headers sever `window.opener`, which is why
 * MSAL hands the response over through the redirect bridge. The app itself never uses the
 * redirect flow, so the main window never receives these parameters.
 */
function isEntraResponseWindow(): boolean {
  if (authConfig.mode !== "entra") return false;
  const responseParams = `${window.location.hash}&${window.location.search}`;
  return /[#?&](code|error)=/.test(responseParams) && /[#?&]state=/.test(responseParams);
}

async function startApp(): Promise<void> {
  if (isEntraResponseWindow()) {
    // Hand the auth response to the main window (MSAL closes the popup); never render the app here.
    const { broadcastResponseToMainFrame } = await import("@azure/msal-browser/redirect-bridge");
    await broadcastResponseToMainFrame();
    return;
  }

  const rootElement = document.getElementById("root");
  if (!rootElement) throw new Error("Root element #root was not found.");

  registerDefaultDocumentServices();
  // The backend has no SignalR hub: a run is followed through its events.
  registerRunEventSource(createJournalRunEventSource());
  // A failure in the identity provider is reported by the auth slice, which shows the sign-in page.
  await Promise.all([startMockApiIfEnabled(), getIdentityProvider().catch(() => null)]);
  createRoot(rootElement).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

void startApp();
