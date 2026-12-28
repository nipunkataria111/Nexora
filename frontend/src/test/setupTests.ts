import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterAll, afterEach, beforeAll } from "vitest";
import { clearRagApiKey } from "../api/ragApiKey";
import { clearProjectReferenceCache } from "../features/projectConfiguration/api/projectConfigurationApi";
import { invalidateProjectRecords } from "../features/projects";
import { resetMockDatabase } from "./mocks/handlers";
import { server } from "./server";

// jsdom does not implement scrolling; the chat view scrolls to the latest message.
window.scrollTo = () => undefined;

// Full-app renders lazy-load route chunks, which can exceed the 1s default on a cold run.
configure({ asyncUtilTimeout: 5000 });

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  cleanup();
  server.resetHandlers();
  resetMockDatabase();
  // Request caches outlive a test; the mock database they mirror was just reset.
  invalidateProjectRecords();
  clearProjectReferenceCache();
  clearRagApiKey();
  // The remembered active project would otherwise carry over into the next test.
  window.localStorage.clear();
});
afterAll(() => server.close());
