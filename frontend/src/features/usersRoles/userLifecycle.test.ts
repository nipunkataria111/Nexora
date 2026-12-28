import { describe, expect, it } from "vitest";
import {
  formatStatusLabel,
  getAvailableStatusChanges,
  getStatusTone,
  isApprovedStatus,
  isRestrictiveChange,
  STATUS_CHANGE_ACTION,
} from "./userLifecycle";
import { SNAPSHOT } from "../../test/authzSnapshot";

describe("userLifecycle", () => {
  it("makes the backend's status names readable, and shows unknown ones as sent", () => {
    expect(formatStatusLabel("PendingApproval")).toBe("Pending approval");
    expect(formatStatusLabel("Approved")).toBe("Approved");
    expect(formatStatusLabel("Disabled")).toBe("Disabled");
    expect(formatStatusLabel("")).toBe("");
    expect(formatStatusLabel("Suspended")).toBe("Suspended");
  });

  it("treats only an explicit Approved as approved", () => {
    expect(isApprovedStatus("Approved")).toBe(true);
    expect(isApprovedStatus(" approved ")).toBe(true);
    ["PendingApproval", "Rejected", "Disabled", "", "Unknown"].forEach((status) =>
      expect(isApprovedStatus(status)).toBe(false),
    );
  });

  it("gives each status a tone, with anything unknown needing attention", () => {
    expect(getStatusTone("Approved")).toBe("success");
    expect(getStatusTone("Rejected")).toBe("danger");
    expect(getStatusTone("Disabled")).toBe("neutral");
    expect(getStatusTone("PendingApproval")).toBe("warning");
    expect(getStatusTone("Whatever")).toBe("warning");
  });

  it("offers only the changes that make sense for a status", () => {
    expect(getAvailableStatusChanges("PendingApproval")).toEqual(["approve", "reject"]);
    expect(getAvailableStatusChanges("Rejected")).toEqual(["approve"]);
    expect(getAvailableStatusChanges("Approved")).toEqual(["disable"]);
    expect(getAvailableStatusChanges("Disabled")).toEqual(["enable"]);
  });

  it("offers nothing for a status it doesn't know, rather than guessing", () => {
    expect(getAvailableStatusChanges("Suspended")).toEqual([]);
    expect(getAvailableStatusChanges("")).toEqual([]);
  });

  it("names an action the backend actually has for each change (read from its exported registry, not retyped)", () => {
    const platformActions = new Set(
      SNAPSHOT.actions
        .filter((action) => action.scope === "platform" && action.status === "active")
        .map((action) => action.id),
    );
    for (const action of Object.values(STATUS_CHANGE_ACTION))
      expect(platformActions.has(action)).toBe(true);
    expect(new Set(Object.values(STATUS_CHANGE_ACTION)).size).toBe(
      Object.keys(STATUS_CHANGE_ACTION).length,
    ); // one action per change
  });

  it("treats reject and disable as the changes that take access away", () => {
    expect(isRestrictiveChange("reject")).toBe(true);
    expect(isRestrictiveChange("disable")).toBe(true);
    expect(isRestrictiveChange("approve")).toBe(false);
    expect(isRestrictiveChange("enable")).toBe(false);
  });
});
