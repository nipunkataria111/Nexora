import { setupWorker } from "msw/browser";
import { handlers } from "./handlers";

/** Dev-only: serves the mock API in the browser when VITE_ENABLE_MOCK_API=true. */
export async function startMockServiceWorker(): Promise<void> {
  const worker = setupWorker(...handlers);
  await worker.start({ onUnhandledRequest: "bypass", quiet: true });
}
