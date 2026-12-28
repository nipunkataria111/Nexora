import { delay, http, HttpResponse } from "msw";
import {
  API_PREFIX,
  notFoundProblem,
  nowIso,
  readJsonBody,
  readString,
  validationProblem,
} from "./mockHttp";
import { lookupMockProject } from "./projectsHandlers";

/** Mirrors the backend's `ToolResponse`. No tools are seeded: the app creates RAG search. */
interface MockTool extends Record<string, unknown> {
  id: string;
  projectId: string;
  name: string;
}

let tools: MockTool[] = [];

export function resetToolsMockDatabase(): void {
  tools = [];
}

/** Adds a tool to a project, for tests that need one besides RAG search. */
export function seedMockTool(tool: MockTool): void {
  tools = [...tools, tool];
}

const COLLECTION = `${API_PREFIX}/projects/:projectId/tools`;

export const toolsHandlers = [
  http.get(COLLECTION, async ({ params }) => {
    if (!lookupMockProject(String(params.projectId))) return notFoundProblem();
    await delay(100);
    return HttpResponse.json(tools.filter((tool) => tool.projectId === params.projectId));
  }),

  http.post(COLLECTION, async ({ params, request }) => {
    const projectId = String(params.projectId);
    if (!lookupMockProject(projectId)) return notFoundProblem();
    const body = await readJsonBody(request);
    const name = readString(body, "name");
    if (!name) return validationProblem({ name: "Name is required." });
    await delay(150);
    const timestamp = nowIso();
    const createdTool: MockTool = {
      ...body,
      id: crypto.randomUUID(),
      projectId,
      name,
      version: 1,
      createdAt: timestamp,
      updatedAt: timestamp,
    };
    tools = [...tools, createdTool];
    return HttpResponse.json(createdTool);
  }),

  http.put(`${COLLECTION}/:toolId`, async ({ params, request }) => {
    const existingTool = tools.find(
      (tool) => tool.id === params.toolId && tool.projectId === params.projectId,
    );
    if (!existingTool) return notFoundProblem();
    const body = await readJsonBody(request);
    const name = readString(body, "name");
    if (!name) return validationProblem({ name: "Name is required." });
    await delay(150);
    const updatedTool: MockTool = {
      ...existingTool,
      ...body,
      id: existingTool.id,
      projectId: existingTool.projectId,
      name,
      version: Number(existingTool.version ?? 1) + 1,
      updatedAt: nowIso(),
    };
    tools = tools.map((tool) => (tool.id === updatedTool.id ? updatedTool : tool));
    return HttpResponse.json(updatedTool);
  }),
];
