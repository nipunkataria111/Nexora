import { describe, expect, it } from "vitest";
import { evaluateAccess } from "./evaluateAccess";
import {
  ACCESS,
  requireAllOf,
  requireAnyOf,
  type AccessRequirement,
  type AuthorizationSnapshot,
} from "./types";

// Action ids here are arbitrary identifiers: the evaluator knows nothing about what any of them means.
const act = (id: string) => ({ kind: "action", id }) as unknown as AccessRequirement;

function snapshot(over: Partial<AuthorizationSnapshot> = {}): AuthorizationSnapshot {
  return {
    status: "ready",
    platform: { "platform.thing": true, "platform.other": false },
    projects: {
      p1: { status: "ready", actions: { "project.thing": true, "project.other": false } },
    },
    implicitProject: {},
    activeProjectId: "p1",
    ...over,
  };
}

describe("evaluateAccess", () => {
  it("denies everything to someone who isn't signed in", () => {
    expect(evaluateAccess(ACCESS.authenticated, snapshot(), false)).toBe("denied");
    expect(evaluateAccess(act("platform.thing"), snapshot(), false)).toBe("denied");
  });

  it("grants 'authenticated' to any signed-in user, even before access is known", () => {
    expect(evaluateAccess(ACCESS.authenticated, snapshot({ status: "idle" }), true)).toBe(
      "granted",
    );
  });

  it("says pending while the backend hasn't answered, and unavailable when it couldn't", () => {
    expect(evaluateAccess(act("platform.thing"), snapshot({ status: "idle" }), true)).toBe(
      "pending",
    );
    expect(evaluateAccess(act("platform.thing"), snapshot({ status: "loading" }), true)).toBe(
      "pending",
    );
    expect(evaluateAccess(act("platform.thing"), snapshot({ status: "unavailable" }), true)).toBe(
      "unavailable",
    );
  });

  it("follows the backend's answer for a platform action", () => {
    expect(evaluateAccess(act("platform.thing"), snapshot(), true)).toBe("granted");
    expect(evaluateAccess(act("platform.other"), snapshot(), true)).toBe("denied");
  });

  it("answers a project action for the ACTIVE project only", () => {
    expect(evaluateAccess(act("project.thing"), snapshot(), true)).toBe("granted");
    expect(evaluateAccess(act("project.other"), snapshot(), true)).toBe("denied");
    // another project's grant is not this project's
    const other = snapshot({
      projects: {
        p1: { status: "ready", actions: {} },
        p2: { status: "ready", actions: { "project.thing": true } },
      },
    });
    expect(evaluateAccess(act("project.thing"), other, true)).toBe("denied");
    expect(evaluateAccess(act("project.thing"), { ...other, activeProjectId: "p2" }, true)).toBe(
      "granted",
    );
  });

  it("waits for the project: unknown project list, project not answered yet", () => {
    expect(
      evaluateAccess(act("project.thing"), snapshot({ activeProjectId: undefined }), true),
    ).toBe("pending");
    expect(evaluateAccess(act("project.thing"), snapshot({ projects: {} }), true)).toBe("pending");
    expect(
      evaluateAccess(
        act("project.thing"),
        snapshot({ projects: { p1: { status: "loading", actions: {} } } }),
        true,
      ),
    ).toBe("pending");
    expect(
      evaluateAccess(
        act("project.thing"),
        snapshot({ projects: { p1: { status: "unavailable", actions: {} } } }),
        true,
      ),
    ).toBe("unavailable");
  });

  it("denies project actions to someone with no project", () => {
    expect(evaluateAccess(act("project.thing"), snapshot({ activeProjectId: null }), true)).toBe(
      "denied",
    );
    expect(evaluateAccess(act("platform.thing"), snapshot({ activeProjectId: null }), true)).toBe(
      "granted",
    );
  });

  it("without a project, allows only what the backend grants regardless of membership", () => {
    const admin = snapshot({ activeProjectId: null, implicitProject: { "project.thing": true } });
    expect(evaluateAccess(act("project.thing"), admin, true)).toBe("granted");
    expect(evaluateAccess(act("project.other"), admin, true)).toBe("denied");
  });

  it("denies an action the backend never mentioned (default-deny)", () => {
    expect(evaluateAccess(act("nobody.knows"), snapshot(), true)).toBe("denied");
  });

  it("combines requirements without ever turning 'not yet' into a grant", () => {
    const yes = act("platform.thing");
    const no = act("platform.other");
    expect(evaluateAccess(requireAllOf(yes, yes), snapshot(), true)).toBe("granted");
    expect(evaluateAccess(requireAllOf(yes, no), snapshot(), true)).toBe("denied");
    expect(evaluateAccess(requireAnyOf(no, yes), snapshot(), true)).toBe("granted");
    expect(evaluateAccess(requireAnyOf(no, no), snapshot(), true)).toBe("denied");
    const waiting = snapshot({ projects: {} });
    expect(evaluateAccess(requireAllOf(yes, act("project.thing")), waiting, true)).toBe("pending");
    expect(evaluateAccess(requireAnyOf(no, act("project.thing")), waiting, true)).toBe("pending");
    expect(evaluateAccess(requireAnyOf(yes, act("project.thing")), waiting, true)).toBe("granted"); // a grant wins over waiting
    expect(evaluateAccess(requireAllOf(no, act("project.thing")), waiting, true)).toBe("denied"); // a denial wins over waiting
  });

  it("treats an empty anyOf as never granting and an empty allOf as granted", () => {
    expect(evaluateAccess(requireAnyOf(), snapshot(), true)).toBe("denied");
    expect(evaluateAccess(requireAllOf(), snapshot(), true)).toBe("granted");
  });

  it("never grants a requirement it doesn't understand", () => {
    expect(
      evaluateAccess({ kind: "mystery" } as unknown as AccessRequirement, snapshot(), true),
    ).toBe("denied");
  });
});
