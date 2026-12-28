import { describe, expect, it } from "vitest";
import { NAVIGATION_ITEMS } from "../layouts/AppShell/navigation";
import { SNAPSHOT } from "../test/authzSnapshot";
import { ACTION_IDS } from "./actions.generated";
import { evaluateAccess } from "./evaluateAccess";
import { requireAction, type AccessRequirement, type AuthorizationSnapshot } from "./types";

/**
 * Role x action, every expectation read from the backend's exported snapshot (the database's roles and the engine's decisions for them).
 * The frontend must add nothing, remove nothing and invent nothing: a control is enabled exactly when the backend said "allowed".
 */
const ACTIVE_ACTIONS = SNAPSHOT.actions.filter((action) => action.status === "active");

function snapshotFor(role: (typeof SNAPSHOT.roles)[number]): AuthorizationSnapshot {
  // a project role is asked about in the project it is held in; a system role has no project
  return {
    status: "ready",
    platform: role.capabilities.platform,
    projects: {
      p: {
        status: "ready",
        actions: role.scope === "project" ? role.capabilities.project : role.implicitProject,
      },
    },
    implicitProject: role.implicitProject,
    activeProjectId: "p",
  };
}

describe("the generated action ids", () => {
  it("are exactly the backend's active actions (a stale file fails here and in the backend drift test)", () => {
    expect([...ACTION_IDS].sort()).toEqual(ACTIVE_ACTIONS.map((action) => action.id).sort());
  });
});

describe.each(SNAPSHOT.roles.map((rule) => [rule.name, rule] as const))(
  "role %s",
  (_name, role) => {
    const snapshot = snapshotFor(role);

    it("is allowed exactly what the backend allows, for every action", () => {
      for (const action of ACTIVE_ACTIONS) {
        const told =
          action.scope === "platform"
            ? role.capabilities.platform[action.id]
            : snapshot.projects.p.actions[action.id];
        const decision = evaluateAccess(requireAction(action.id as never), snapshot, true);
        expect(decision, `${action.id}`).toBe(told ? "granted" : "denied");
      }
    });

    it("sees exactly the sidebar entries whose requirement the backend's answers satisfy", () => {
      const holds = (rule: AccessRequirement): boolean => {
        if (rule.kind === "authenticated") return true;
        if (rule.kind === "action")
          return (snapshot.platform[rule.id] ?? snapshot.projects.p.actions[rule.id]) === true;
        return rule.kind === "allOf"
          ? rule.requirements.every(holds)
          : rule.requirements.some(holds);
      };
      for (const item of NAVIGATION_ITEMS) {
        expect(evaluateAccess(item.access, snapshot, true) === "granted", item.id).toBe(
          holds(item.access),
        );
      }
    });
  },
);
