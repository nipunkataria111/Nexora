import { http, HttpResponse } from "msw";
import { API_PREFIX, readJsonBody, readString } from "./mockHttp";
import { listRunnableMockWorkflows } from "./workflowsHandlers";

/**
 * Auto mode (`POST /projects/{projectId}/workflow-routing`). The backend asks a model; the mock
 * stands in for it by picking the workflow whose name shares the most words with the request.
 */
function countSharedWords(name: string, instruction: string): number {
  const asked = new Set(instruction.toLowerCase().match(/[a-z]{3,}/g) ?? []);
  return (name.toLowerCase().match(/[a-z]{3,}/g) ?? []).filter((word) => asked.has(word)).length;
}

export const workflowRoutingHandlers = [
  http.post(`${API_PREFIX}/projects/:projectId/workflow-routing`, async ({ params, request }) => {
    const instruction = readString(await readJsonBody(request), "instruction");
    const candidates = listRunnableMockWorkflows(params.projectId)
      .map((workflow) => ({ workflow, score: countSharedWords(workflow.name, instruction) }))
      .sort((first, second) => second.score - first.score);
    const best = candidates[0];
    if (!best || best.score === 0) {
      return HttpResponse.json({
        outcome: best ? "no_match" : "no_workflows",
        workflowId: null,
        workflowName: null,
        reason: "",
      });
    }
    return HttpResponse.json({
      outcome: "matched",
      workflowId: best.workflow.id,
      workflowName: best.workflow.name,
      reason: "Its name matches the request",
    });
  }),
];
