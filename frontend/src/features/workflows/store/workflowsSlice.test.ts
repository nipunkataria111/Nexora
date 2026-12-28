import { describe, expect, it } from "vitest";
import { activeProjectChanged } from "../../projects";
import type { WorkflowSummary } from "../types";
import { loadWorkflows, workflowsReducer } from "./workflowsSlice";

function buildSummary(id: string): WorkflowSummary {
  return {
    id,
    name: id,
    description: "",
    status: "active",
    version: "v1",
    runCount: null,
    approvedScope: "",
    lastRunAt: null,
    assignedRoles: [],
    phase: null,
  };
}

describe("workflows list", () => {
  it("ignores a slow response for the previous project once the project has changed", () => {
    let state = workflowsReducer(undefined, loadWorkflows.pending("request-a", undefined));
    state = workflowsReducer(state, activeProjectChanged("project-b"));
    state = workflowsReducer(state, loadWorkflows.pending("request-b", undefined));

    state = workflowsReducer(
      state,
      loadWorkflows.fulfilled([buildSummary("from-a")], "request-a", undefined),
    );
    expect(state.summaries).toEqual([]);
    expect(state.listStatus).toBe("loading");

    state = workflowsReducer(
      state,
      loadWorkflows.fulfilled([buildSummary("from-b")], "request-b", undefined),
    );
    expect(state.summaries.map((summary) => summary.id)).toEqual(["from-b"]);
    expect(state.listStatus).toBe("succeeded");
  });

  it("ignores a late failure from a superseded request", () => {
    let state = workflowsReducer(undefined, loadWorkflows.pending("request-a", undefined));
    state = workflowsReducer(state, loadWorkflows.pending("request-b", undefined));

    state = workflowsReducer(
      state,
      loadWorkflows.rejected(null, "request-a", undefined, {
        code: "SERVER_ERROR",
        message: "Something went wrong.",
      }),
    );
    expect(state.listStatus).toBe("loading");
    expect(state.listError).toBeNull();
  });
});
