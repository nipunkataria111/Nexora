import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { API_PREFIX } from "../../../test/mocks/mockHttp";
import { server } from "../../../test/server";
import type { WorkflowDetail, WorkflowDetailsFormValues } from "../types";
import {
  buildUpdatePayload,
  fetchWorkflowRoleOptions,
  hasRoleChange,
  normalizeWorkflowDetail,
} from "./workflowsApi";

const workflow: WorkflowDetail = normalizeWorkflowDetail({
  id: "w1",
  name: "Research",
  description: "Finds things.",
  status: "draft",
  entryStepKey: "end",
  steps: [{ key: "end", type: "terminal" }],
  edges: [],
  assignedRoles: [{ id: "role-a", name: "Product Strategist" }],
});

const details = (assignedRoleIds: string[]): WorkflowDetailsFormValues => ({
  name: "Research",
  description: "Finds things.",
  maxTokens: "",
  assignedRoleIds,
});

describe("workflow assigned roles", () => {
  it("asks the role options endpoint, not the workflow list", async () => {
    server.use(
      http.get(`${API_PREFIX}/projects/:projectId/workflows/role-options`, () =>
        HttpResponse.json({ items: [{ id: "role-a", name: "Product Strategist" }] }),
      ),
    );
    await expect(fetchWorkflowRoleOptions("project-1")).resolves.toEqual([
      { id: "role-a", name: "Product Strategist", description: "" },
    ]);
  });

  it("reads them from the backend", () => {
    expect(workflow.assignedRoles).toEqual([
      { id: "role-a", name: "Product Strategist", description: "" },
    ]);
  });

  it("sends the assignment only when it changed, so other saves keep it", () => {
    expect(hasRoleChange(workflow, ["role-a"])).toBe(false);
    expect(buildUpdatePayload(workflow, { details: details(["role-a"]) })).not.toHaveProperty(
      "assignedRoleIds",
    );
    expect(
      buildUpdatePayload(workflow, { steps: [], workflowTypeId: "sequential" }),
    ).not.toHaveProperty("assignedRoleIds");
  });

  it("never sends roles for a workflow in a phase: the phase's roles decide", () => {
    const inPhase = {
      ...workflow,
      phase: {
        id: "phase-1",
        name: "Discovery",
        roleRestricted: true,
        roles: workflow.assignedRoles,
      },
    };
    expect(buildUpdatePayload(inPhase, { details: details(["role-b"]) })).not.toHaveProperty(
      "assignedRoleIds",
    );
  });

  it.each([[["role-b"]], [["role-a", "role-b"]], [[] as string[]]])(
    "sends a changed assignment %j",
    (roleIds) => {
      expect(buildUpdatePayload(workflow, { details: details(roleIds) })).toHaveProperty(
        "assignedRoleIds",
        roleIds,
      );
    },
  );
});
