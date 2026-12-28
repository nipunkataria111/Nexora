import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { ToolSummary } from "../../tools";
import { AgentToolPicker } from "./AgentToolPicker";

function tool(id: string, changes: Partial<ToolSummary> = {}): ToolSummary {
  return {
    id,
    name: id,
    description: "",
    effect: "read",
    integration: null,
    enabled: true,
    target: "https://tools.example.com",
    parametersSchema: {},
    requiresApproval: false,
    updateFields: {},
    ...changes,
  };
}

const unusable = {
  id: "i1",
  name: "Tracker",
  isAvailable: false,
  isAssignable: false,
  unavailableReason: "disconnected",
};

describe("agent tool picker", () => {
  it("groups tools, marks what they do and refuses a new mapping of an unusable one", async () => {
    const onToggle = vi.fn();
    const user = userEvent.setup();
    render(
      <AgentToolPicker
        tools={[
          tool("lookup", { requiresApproval: true }),
          tool("tracker__search", { integration: unusable }),
        ]}
        selectedIds={[]}
        hasLoadFailed={false}
        onToggle={onToggle}
      />,
    );
    await user.click(screen.getByText("Mapped tools (0 selected)"));

    expect(screen.getByRole("group", { name: "REST tools" })).toHaveTextContent("Needs approval");
    expect(screen.getByRole("group", { name: "Tracker" })).toHaveTextContent(
      "The integration is disconnected.",
    );
    expect(screen.getByRole("checkbox", { name: /tracker__search/ })).toBeDisabled();
    await user.click(screen.getByRole("checkbox", { name: /lookup/ }));
    expect(onToggle).toHaveBeenCalledWith("lookup", true);

    await user.type(screen.getByRole("searchbox", { name: "Search tools" }), "nothing");
    expect(screen.getByText("No tools match the search.")).toBeInTheDocument();
  });

  it("says when the tools couldn't be loaded", () => {
    render(<AgentToolPicker tools={[]} selectedIds={[]} hasLoadFailed onToggle={vi.fn()} />);
    expect(screen.getByText(/Couldn’t load project tools/)).toBeInTheDocument();
  });
});
