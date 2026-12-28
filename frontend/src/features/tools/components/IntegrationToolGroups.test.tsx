import { render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";
import { EMPTY_TOOL, type ToolRecord } from "../toolsApi";
import { IntegrationToolGroups } from "./IntegrationToolGroups";

const integrationTool: ToolRecord = {
  ...EMPTY_TOOL,
  id: "t1",
  name: "tracker__search",
  effect: "external",
  requiresApproval: true,
  integration: {
    id: "i1",
    name: "Tracker",
    isAvailable: false,
    isAssignable: false,
    unavailableReason: "disconnected",
  },
};
const restTool: ToolRecord = { ...EMPTY_TOOL, id: "t2", name: "lookup", integration: null };

function renderGroups(tools: ToolRecord[]) {
  const router = createMemoryRouter([
    { path: "/", element: <IntegrationToolGroups tools={tools} /> },
  ]);
  render(<RouterProvider router={router} />);
}

describe("integration tools on the Tools page", () => {
  it("are listed by integration, read-only, with why they can't run", () => {
    renderGroups([integrationTool, restTool]);
    const table = screen.getByRole("table", { name: "Tools of Tracker" });
    expect(within(table).getByText("tracker__search")).toBeInTheDocument();
    expect(within(table).getByText("The integration is disconnected.")).toBeInTheDocument();
    expect(within(table).queryByText("lookup")).not.toBeInTheDocument();
    expect(within(table).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Manage Tracker" })).toHaveAttribute(
      "href",
      "/integrations?integration=i1",
    );
  });

  it("add nothing when there are none", () => {
    renderGroups([restTool]);
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});
