import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { server } from "../../../test/server";
import type { WorkflowRun } from "../types";
import { fetchWorkflowRuns, mergeRunPages, parseTimeSpan, RUNS_PAGE_SIZE } from "./historyApi";

describe("parseTimeSpan", () => {
  it.each([
    ["00:00:00", 0],
    ["00:01:02", 62],
    ["00:00:03.5000000", 3.5],
    ["01:02:03", 3723],
    ["2.00:00:01", 172_801],
    ["-00:00:05", -5],
  ])("reads %s as %s seconds", (value, seconds) => {
    expect(parseTimeSpan(value)).toBeCloseTo(seconds);
  });

  it.each([[""], ["soon"], ["12:34"], [null], [undefined], [90]])("rejects %s", (value) => {
    expect(parseTimeSpan(value)).toBeNull();
  });
});

describe("fetchWorkflowRuns", () => {
  const RUNS_PATH = "*/api/projects/:projectId/workflows/:workflowId/runs";

  it("asks for one page of runs and reads each run's failure code", async () => {
    const requested: string[] = [];
    server.use(
      http.get(RUNS_PATH, ({ request }) => {
        requested.push(new URL(request.url).search);
        return HttpResponse.json([
          { id: "run-1", status: "Failed", failureCode: "provider.http.504", canResume: true },
        ]);
      }),
    );

    const page = await fetchWorkflowRuns("project-1", "workflow-1", { page: 2 });

    expect(requested).toEqual([`?page=2&pageSize=${RUNS_PAGE_SIZE}`]);
    expect(page.runs[0]).toMatchObject({ failureCode: "provider.http.504", canResume: true });
    // A short page is the last one.
    expect(page.hasMore).toBe(false);
  });

  it("reads a full page as possibly followed by older runs", async () => {
    server.use(
      http.get(RUNS_PATH, () =>
        HttpResponse.json(
          Array.from({ length: RUNS_PAGE_SIZE }, (_, index) => ({ id: `run-${index}` })),
        ),
      ),
    );
    const page = await fetchWorkflowRuns("project-1", "workflow-1");
    expect(page.hasMore).toBe(true);
    expect(page.runs[0].failureCode).toBe("");
  });
});

describe("mergeRunPages", () => {
  const run = (id: string, createdAt: string, status = "Completed") =>
    ({ id, createdAt, status }) as WorkflowRun;

  it("keeps each run once, its newest copy, newest first", () => {
    const merged = mergeRunPages(
      [run("b", "2026-11-02T00:00:00Z", "Running"), run("c", "2026-11-03T00:00:00Z")],
      [run("b", "2026-11-02T00:00:00Z", "Pending"), run("a", "2026-11-01T00:00:00Z")],
    );
    expect(merged.map(({ id, status }) => `${id}:${status}`)).toEqual([
      "c:Completed",
      "b:Running",
      "a:Completed",
    ]);
  });
});
