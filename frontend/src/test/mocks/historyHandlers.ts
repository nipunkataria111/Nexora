import { http, HttpResponse } from "msw";
import { MOCK_HISTORY_JOURNALS, MOCK_HISTORY_RUNS, type MockHistoryRun } from "./historyMockData";
import { API_PREFIX, notFoundProblem } from "./mockHttp";
import { lookupMockProject } from "./projectsHandlers";

/** `WorkflowRunHistoryResponse`: the seed minus the workflow it belongs to. */
function toRunResponse(run: MockHistoryRun) {
  return {
    id: run.id,
    runBy: run.runBy,
    agent: run.agent,
    status: run.status,
    currentStep: run.currentStep,
    duration: run.duration,
    createdAt: run.createdAt,
    updatedAt: run.updatedAt,
  };
}

/**
 * Run history and journals for the History screen. Handlers answer only the runs seeded in
 * `historyMockData`; any other run falls through to `runsHandlers` (runs started in a test).
 */
export const historyHandlers = [
  // Paged like the backend: `page` is 1-based, newest runs first.
  http.get(
    `${API_PREFIX}/projects/:projectId/workflows/:workflowId/runs`,
    ({ params, request }) => {
      if (!lookupMockProject(String(params.projectId))) return notFoundProblem();
      const query = new URL(request.url).searchParams;
      const page = Math.max(1, Number(query.get("page") ?? 1));
      const pageSize = Math.max(1, Number(query.get("pageSize") ?? 50));
      const runs = MOCK_HISTORY_RUNS.filter((run) => run.workflowId === params.workflowId).sort(
        (first, second) => Date.parse(second.createdAt) - Date.parse(first.createdAt),
      );
      return HttpResponse.json(
        runs.slice((page - 1) * pageSize, page * pageSize).map(toRunResponse),
      );
    },
  ),

  http.get(`${API_PREFIX}/projects/:projectId/runs/:runId/journal`, ({ params, request }) => {
    const journal = MOCK_HISTORY_JOURNALS[String(params.runId)];
    if (!journal) return undefined;
    // Paged like the backend: `after` is the last sequence already read.
    const after = Number(new URL(request.url).searchParams.get("after") ?? 0);
    return HttpResponse.json(journal.filter((event) => event.sequence > after));
  }),
];
