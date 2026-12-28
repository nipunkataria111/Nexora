import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";
import { normalizeProjectDetail } from "../api/projectConfigurationApi";
import { buildConfigurePath } from "../projectRoutes";
import { ConfigurationTab, KnowledgeTab } from "./ProjectOverviewTabs";

const project = normalizeProjectDetail({ id: "project-1", name: "Demo" });

function renderTab(tab: ReactElement) {
  const router = createMemoryRouter([{ path: "*", element: tab }], { initialEntries: ["/"] });
  render(<RouterProvider router={router} />);
  return router;
}

const opened = (router: ReturnType<typeof renderTab>) =>
  `${router.state.location.pathname}${router.state.location.search}`;

describe("project overview tab actions", () => {
  it("opens the configuration with a button, not a link", async () => {
    const router = renderTab(<ConfigurationTab project={project} />);
    expect(screen.queryByRole("link")).not.toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole("button", { name: "Open configuration" }));
    await waitFor(() => expect(opened(router)).toBe(buildConfigurePath(project.id)));
  });

  it("opens a section to manage with a button", async () => {
    const router = renderTab(<KnowledgeTab project={project} />);

    await userEvent.setup().click(screen.getByRole("button", { name: "Manage" }));
    await waitFor(() => expect(opened(router)).toBe(buildConfigurePath(project.id, "knowledge")));
  });
});
