import { describe, expect, it } from "vitest";
import type { ToolSummary } from "../../tools";
import { groupAgentTools, REST_GROUP_LABEL } from "./agentToolGroups";

function tool(id: string, changes: Partial<ToolSummary> = {}): ToolSummary {
  return {
    id,
    name: id,
    description: `${id} description`,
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

const integration = {
  id: "i1",
  name: "Tracker",
  isAvailable: true,
  isAssignable: true,
  unavailableReason: "",
};
const broken = {
  ...integration,
  isAvailable: false,
  isAssignable: false,
  unavailableReason: "definition_changed",
};
const notConnected = {
  ...integration,
  isAvailable: false,
  unavailableReason: "credential_unavailable",
};

const tools = [
  tool("tracker__search", { integration }),
  tool("tracker__wipe", { integration: broken }),
  tool("lookup"),
];

describe("agent tool groups", () => {
  it("lists REST tools first, then each integration", () => {
    expect(groupAgentTools(tools, [], "").map((group) => group.label)).toEqual([
      REST_GROUP_LABEL,
      "Tracker",
    ]);
  });

  it("keeps an unusable mapped tool removable, and refuses to add an unmapped one", () => {
    const optionOf = (selected: string[]) => groupAgentTools(tools, selected, "wipe")[0].options[0];
    expect(optionOf([]).isSelectable).toBe(false);
    expect(optionOf(["tracker__wipe"])).toMatchObject({ isSelectable: true, isSelected: true });
    expect(optionOf([]).note).toBe("The definition changed and needs a new review.");
  });

  it("lets a tool be added by someone who hasn't connected their own account", () => {
    const [group] = groupAgentTools(
      [tool("tracker__search", { integration: notConnected })],
      [],
      "",
    );
    expect(group.options[0]).toMatchObject({
      isSelectable: true,
      note: "Connect your account to this integration to use its tools.",
    });
  });

  it("searches names, descriptions and the integration's name", () => {
    const found = (search: string) =>
      groupAgentTools(tools, [], search).flatMap((group) =>
        group.options.map((option) => option.tool.id),
      );
    expect(found("look")).toEqual(["lookup"]);
    expect(found("TRACKER")).toEqual(["tracker__search", "tracker__wipe"]);
    expect(found("nothing like it")).toEqual([]);
  });
});
