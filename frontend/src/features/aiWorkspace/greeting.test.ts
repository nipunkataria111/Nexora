import { describe, expect, it } from "vitest";
import { buildWorkspaceGreeting, getTimeOfDayGreeting } from "./greeting";

describe("getTimeOfDayGreeting", () => {
  it.each([
    [new Date(2026, 9, 23, 0, 0), "Good morning"],
    [new Date(2026, 9, 23, 11, 59), "Good morning"],
    [new Date(2026, 9, 23, 12, 0), "Good afternoon"],
    [new Date(2026, 9, 23, 17, 59), "Good afternoon"],
    [new Date(2026, 9, 23, 18, 0), "Good evening"],
  ])("greets at %s with %s", (now, expectedGreeting) => {
    expect(getTimeOfDayGreeting(now)).toBe(expectedGreeting);
  });
});

describe("buildWorkspaceGreeting", () => {
  const afternoon = new Date(2026, 9, 23, 14, 0);

  it("addresses the user by first name", () => {
    expect(buildWorkspaceGreeting("Michael Lee", afternoon)).toBe("Good afternoon, Michael.");
  });

  it("omits the name when there is no signed-in user", () => {
    expect(buildWorkspaceGreeting(null, afternoon)).toBe("Good afternoon.");
    expect(buildWorkspaceGreeting("   ", afternoon)).toBe("Good afternoon.");
  });
});
