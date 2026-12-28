import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { createMemoryRouter, RouterProvider } from "react-router";
import { AuthProvider } from "../auth/AuthProvider";
import { routes } from "../router/routes";
import { createAppStore } from "../store/store";

/** Renders the full app (store + auth + router) at `initialPath`, backed by the MSW mock API. */
/**
 * How long a test waits for a lazily loaded page's first render. The AI Workspace page loads its
 * markdown renderer with it, which can take longer than the default wait while tests run in parallel.
 */
export const FIRST_RENDER_TIMEOUT_MS = 12_000;

export function renderApp(initialPath: string) {
  const store = createAppStore();
  const router = createMemoryRouter(routes, { initialEntries: [initialPath] });
  const user = userEvent.setup();

  render(
    <Provider store={store}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </Provider>,
  );

  return { store, router, user };
}
