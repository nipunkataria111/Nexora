import { http, HttpResponse } from "msw";
import { API_PREFIX, notFoundProblem, validationProblem } from "./mockHttp";
import { lookupMockProject } from "./projectsHandlers";
import { mockRunJournal, publishMockRunEvents } from "./rabbitMqHandlers";

interface MockRun {
  id: string;
  projectId: string;
  workflowId: string;
  instruction: string;
}

let runs: MockRun[] = [];

export function resetRunsMockDatabase(): void {
  runs = [];
}

const COLLECTION = `${API_PREFIX}/projects/:projectId/runs`;
const RESOURCE = `${COLLECTION}/:runId`;

/** `RunResponse`. The mock run has already finished, so a client sees its result at once. */
function toRunResponse(run: MockRun) {
  const now = new Date().toISOString();
  return {
    id: run.id,
    projectId: run.projectId,
    workflowId: run.workflowId,
    status: "Completed",
    configVersion: "mock",
    currentStep: "done",
    createdAt: now,
    updatedAt: now,
  };
}

function findRun(projectId: unknown, runId: unknown): MockRun | null {
  return runs.find((run) => run.projectId === projectId && run.id === runId) ?? null;
}

export const runsHandlers = [
  // Mirrors StartRunFormRequest: only workflowId and instruction are accepted.
  http.post(COLLECTION, async ({ params, request }) => {
    const projectId = String(params.projectId);
    if (!lookupMockProject(projectId)) return notFoundProblem();
    const body = (await request.json()) as Record<string, unknown>;
    const workflowId = String(body.workflowId ?? "").trim();
    const instruction = String(body.instruction ?? "").trim();
    const fieldErrors: Record<string, string> = {};
    if (!workflowId) fieldErrors.workflowId = "WorkflowId is required.";
    if (!instruction) fieldErrors.instruction = "Instruction is required.";
    if (Object.keys(fieldErrors).length > 0) return validationProblem(fieldErrors);

    const run = { id: crypto.randomUUID(), projectId, workflowId, instruction };
    runs = [...runs, run];
    publishMockRunEvents(run, { id: "agent-prd-analyst", name: "PRD Analyst Agent" });
    return HttpResponse.json(toRunResponse(run), { status: 202 });
  }),

  http.get(RESOURCE, ({ params }) => {
    const run = findRun(params.projectId, params.runId);
    return run ? HttpResponse.json(toRunResponse(run)) : notFoundProblem();
  }),

  // The mock server runs no model, so its summary only says what the run was asked; the real one is written by the backend.
  http.get(`${RESOURCE}/summary`, ({ params }) => {
    const run = findRun(params.projectId, params.runId);
    if (!run) return notFoundProblem();
    return HttpResponse.json({
      status: "succeeded",
      summary: `Mock summary: this run was asked to "${run.instruction}".`,
    });
  }),

  http.get(`${RESOURCE}/journal`, ({ params }) => {
    const run = findRun(params.projectId, params.runId);
    if (!run) return notFoundProblem();
    return HttpResponse.json(mockRunJournal(run.id));
  }),

  // `ApprovalDecisionRequest` → 202 `ApprovalDecisionResponse`. Mock runs never pause, but a
  // decision on a known run (also `approveAllForRun`) is accepted the way the backend accepts one.
  http.post(`${RESOURCE}/approvals/:approvalId`, async ({ params, request }) => {
    if (!findRun(params.projectId, params.runId)) return notFoundProblem();
    const body = (await request.json()) as { approved?: unknown };
    if (typeof body.approved !== "boolean") {
      return validationProblem({ approved: "Approved is required." });
    }
    return HttpResponse.json(
      { approvalId: String(params.approvalId), status: body.approved ? "Approved" : "Rejected" },
      { status: 202 },
    );
  }),

  // `HumanInputRequest` → `HumanInputResponse`, the same way for a run that never asks.
  http.post(`${RESOURCE}/inputs/:inputId`, async ({ params, request }) => {
    if (!findRun(params.projectId, params.runId)) return notFoundProblem();
    // The picked options and/or text; one of them is needed.
    const body = (await request.json()) as { selectedOptions?: unknown; response?: unknown };
    const hasPicks = Array.isArray(body.selectedOptions) && body.selectedOptions.length > 0;
    const hasText = typeof body.response === "string" && body.response.trim() !== "";
    if (!hasPicks && !hasText) {
      return validationProblem({ response: "Choose an option or enter a response." });
    }
    return HttpResponse.json({ inputId: String(params.inputId), status: "Provided" });
  }),

  http.get(`${RESOURCE}/artifacts`, ({ params }) =>
    findRun(params.projectId, params.runId) ? HttpResponse.json([]) : notFoundProblem(),
  ),
];
