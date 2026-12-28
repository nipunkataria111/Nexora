import { delay, http, HttpResponse } from "msw";
import {
  API_PREFIX,
  notFoundProblem,
  nowIso,
  readJsonBody,
  readOptionalNumber,
  readString,
  validationProblem,
} from "./mockHttp";
import { lookupMockAgent } from "./agentsHandlers";
import { lookupMockProject } from "./projectsHandlers";
import {
  createSeedWorkflows,
  MOCK_WORKFLOW_TYPES,
  type MockWorkflow,
  type MockWorkflowStep,
} from "./workflowsMockData";

let workflows = createSeedWorkflows();

export function resetWorkflowsMockDatabase(): void {
  workflows = createSeedWorkflows();
}

function findWorkflow(projectId: unknown, workflowId: unknown): MockWorkflow | null {
  return (
    workflows.find(
      (candidate) => candidate.projectId === projectId && candidate.id === workflowId,
    ) ?? null
  );
}

/** A project's workflows that can run, for the other mock handlers. */
export function listRunnableMockWorkflows(projectId: unknown): MockWorkflow[] {
  return workflows.filter((workflow) => workflow.projectId === projectId && workflow.isEnabled);
}

function readSteps(body: Record<string, unknown>): MockWorkflowStep[] {
  return Array.isArray(body.steps)
    ? body.steps.filter(
        (step): step is MockWorkflowStep =>
          typeof step === "object" && step !== null && typeof step.stepId === "string",
      )
    : [];
}

/** `CreateWorkflowRequest` is the type, name, description and status only. */
const CREATE_WORKFLOW_FIELDS = ["workflowTypeId", "name", "description", "status"];

const WORKFLOW_STATUS_VALUES = ["Active", "Inactive"];

/** `UpdateWorkflowRequest` → stored fields (it has no `status`). */
function readWorkflowFields(body: Record<string, unknown>) {
  return {
    workflowTypeId: readString(body, "workflowTypeId"),
    name: readString(body, "name"),
    description: readString(body, "description"),
    entryStepId: readString(body, "entryStepId") || null,
    steps: readSteps(body),
    isEnabled: body.isEnabled === true,
    inputDefinitions: null,
    maxTokens: readOptionalNumber(body, "maxTokens") ?? 200_000,
    maxCost: readOptionalNumber(body, "maxCost") ?? 20,
    maxTurns: readOptionalNumber(body, "maxTurns") ?? 50,
    maxToolCalls: readOptionalNumber(body, "maxToolCalls") ?? 100,
    handoffPolicy: body.handoffPolicy ?? null,
  };
}

function validateWorkflow(
  projectId: string,
  fields: Pick<MockWorkflow, "name" | "workflowTypeId">,
  workflowId: string | null,
) {
  const fieldErrors: Record<string, string> = {};
  if (!fields.name) fieldErrors.name = "Name is required.";
  else if (
    workflows.some(
      (candidate) =>
        candidate.projectId === projectId &&
        candidate.id !== workflowId &&
        candidate.name.toLowerCase() === fields.name.toLowerCase(),
    )
  ) {
    fieldErrors.name = "A workflow with this name already exists.";
  }
  if (!MOCK_WORKFLOW_TYPES.some((workflowType) => workflowType.id === fields.workflowTypeId)) {
    fieldErrors.workflowTypeId = "Choose a workflow type.";
  }
  return fieldErrors;
}

/** Issues the backend's workflow validation might report. */
function findWorkflowIssues(workflow: MockWorkflow) {
  return [
    ...(workflow.steps.length === 0
      ? [
          {
            severity: "error",
            code: "workflow.empty",
            path: `workflows/${workflow.id}`,
            message: `${workflow.name} has no steps.`,
          },
        ]
      : []),
    ...workflow.steps
      .filter((step) => !step.objective.trim())
      .map((step) => ({
        severity: "error",
        code: "step.objective_required",
        path: `workflows/${workflow.id}/steps/${step.stepId}`,
        message: "Give every step an objective.",
      })),
  ];
}

/** Step ids a run would reach from the entry step, in order (parallel branches included). */
function planRun(workflow: MockWorkflow): string[] {
  const stepsById = new Map(workflow.steps.map((step) => [step.stepId, step]));
  const plannedIds: string[] = [];
  let pendingIds = workflow.entryStepId ? [workflow.entryStepId] : [];
  while (pendingIds.length > 0) {
    const nextIds: string[] = [];
    pendingIds.forEach((stepId) => {
      const step = stepsById.get(stepId);
      if (!step || plannedIds.includes(stepId)) return;
      plannedIds.push(stepId);
      nextIds.push(
        ...step.transitions.map((transition) => transition.targetStepId),
        ...(step.nextStepId ? [step.nextStepId] : []),
      );
    });
    pendingIds = nextIds;
  }
  return plannedIds;
}

type NewMockWorkflow = Omit<
  MockWorkflow,
  "id" | "version" | "definitionHash" | "createdAt" | "updatedAt"
>;

function storeNewWorkflow(fields: NewMockWorkflow): MockWorkflow {
  const id = crypto.randomUUID();
  const createdWorkflow: MockWorkflow = {
    ...fields,
    id,
    version: 1,
    definitionHash: `hash-${id}-1`,
    createdAt: nowIso(),
    updatedAt: nowIso(),
  };
  workflows = [...workflows, createdWorkflow];
  return createdWorkflow;
}

function storeUpdatedWorkflow(
  existingWorkflow: MockWorkflow,
  changes: Partial<NewMockWorkflow>,
): MockWorkflow {
  const version = existingWorkflow.version + 1;
  const updatedWorkflow: MockWorkflow = {
    ...existingWorkflow,
    ...changes,
    version,
    definitionHash: `hash-${existingWorkflow.id}-${version}`,
    updatedAt: nowIso(),
  };
  workflows = workflows.map((candidate) =>
    candidate === existingWorkflow ? updatedWorkflow : candidate,
  );
  return updatedWorkflow;
}

const COLLECTION = `${API_PREFIX}/projects/:projectId/workflows`;
const RESOURCE = `${COLLECTION}/:workflowId`;

export const workflowsHandlers = [
  http.get(`${API_PREFIX}/projects/:projectId/workflow-types`, () =>
    HttpResponse.json(MOCK_WORKFLOW_TYPES),
  ),

  http.get(COLLECTION, async ({ params }) => {
    if (!lookupMockProject(String(params.projectId))) return notFoundProblem();
    await delay(150);
    // `{ items, page }`, as the backend pages every list
    return HttpResponse.json({
      items: workflows.filter((workflow) => workflow.projectId === params.projectId),
      page: { limit: 200, nextCursor: null },
    });
  }),

  http.get(RESOURCE, async ({ params }) => {
    await delay(120);
    const workflow = findWorkflow(params.projectId, params.workflowId);
    if (!workflow) return notFoundProblem();
    // Like the backend, each agent step names its agent beside its id.
    return HttpResponse.json({
      ...workflow,
      steps: workflow.steps.map((step) => ({
        ...step,
        agentName: step.agentId
          ? (lookupMockAgent(workflow.projectId, step.agentId)?.name ?? null)
          : null,
      })),
    });
  }),

  http.post(COLLECTION, async ({ params, request }) => {
    const projectId = String(params.projectId);
    if (!lookupMockProject(projectId)) return notFoundProblem();
    const body = await readJsonBody(request);
    // Fields `CreateWorkflowRequest` doesn't have are rejected, so stale payloads fail loudly.
    const unknownFields = Object.keys(body).filter(
      (fieldName) => !CREATE_WORKFLOW_FIELDS.includes(fieldName),
    );
    if (unknownFields.length > 0) {
      return validationProblem(
        Object.fromEntries(unknownFields.map((fieldName) => [fieldName, "Unknown field."])),
      );
    }
    const fields = readWorkflowFields(body);
    const fieldErrors = validateWorkflow(projectId, fields, null);
    if (Object.keys(fieldErrors).length > 0) return validationProblem(fieldErrors);
    await delay(300);
    const status = readString(body, "status") || "Inactive";
    return HttpResponse.json(
      storeNewWorkflow({ ...fields, projectId, status, isEnabled: status === "Active" }),
    );
  }),

  http.post(`${RESOURCE}/duplicate`, async ({ params, request }) => {
    const original = findWorkflow(params.projectId, params.workflowId);
    if (!original) return notFoundProblem();
    const name = readString(await readJsonBody(request), "name") || `${original.name} (copy)`;
    const fieldErrors = validateWorkflow(original.projectId, { ...original, name }, null);
    if (Object.keys(fieldErrors).length > 0) return validationProblem(fieldErrors);
    await delay(300);
    return HttpResponse.json(
      storeNewWorkflow({ ...original, name, status: "Inactive", isEnabled: false }),
    );
  }),

  http.put(`${RESOURCE}/status`, async ({ params, request }) => {
    const existingWorkflow = findWorkflow(params.projectId, params.workflowId);
    if (!existingWorkflow) return notFoundProblem();
    const status = readString(await readJsonBody(request), "status");
    if (!WORKFLOW_STATUS_VALUES.includes(status)) {
      return validationProblem({ status: "Status must be Active or Inactive." });
    }
    await delay(200);
    return HttpResponse.json(
      storeUpdatedWorkflow(existingWorkflow, { status, isEnabled: status === "Active" }),
    );
  }),

  http.put(RESOURCE, async ({ params, request }) => {
    const existingWorkflow = findWorkflow(params.projectId, params.workflowId);
    if (!existingWorkflow) return notFoundProblem();
    const fields = readWorkflowFields(await readJsonBody(request));
    const fieldErrors = validateWorkflow(existingWorkflow.projectId, fields, existingWorkflow.id);
    if (Object.keys(fieldErrors).length > 0) return validationProblem(fieldErrors);
    await delay(300);
    return HttpResponse.json(storeUpdatedWorkflow(existingWorkflow, fields));
  }),

  http.delete(RESOURCE, async ({ params }) => {
    const workflow = findWorkflow(params.projectId, params.workflowId);
    if (!workflow) return notFoundProblem();
    await delay(200);
    workflows = workflows.filter((candidate) => candidate !== workflow);
    return new HttpResponse(null, { status: 200 });
  }),

  http.post(`${RESOURCE}/validate`, async ({ params }) => {
    const project = lookupMockProject(String(params.projectId));
    const workflow = findWorkflow(params.projectId, params.workflowId);
    if (!project || !workflow) return notFoundProblem();
    await delay(400);
    const issues = findWorkflowIssues(workflow);
    return HttpResponse.json({
      valid: issues.length === 0,
      configVersion: project.configVersion,
      issues,
    });
  }),

  http.post(`${RESOURCE}/dry-run`, async ({ params }) => {
    const workflow = findWorkflow(params.projectId, params.workflowId);
    if (!workflow) return notFoundProblem();
    await delay(400);
    const issues = findWorkflowIssues(workflow);
    return HttpResponse.json({
      workflowId: workflow.id,
      status: issues.length === 0 ? "Planned" : "Invalid",
      valid: issues.length === 0,
      plannedSteps: issues.length === 0 ? planRun(workflow) : [],
      issues,
    });
  }),
];
