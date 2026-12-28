import { http, HttpResponse } from "msw";
import { MOCK_PRIMARY_PROJECT_ID } from "./projectsMockData";
import { API_PREFIX, notFoundProblem } from "./mockHttp";

/**
 * Knowledge documents (`/knowledge`): approved copies of a run's final output. Like the real
 * backend, approving a run twice returns the first document (200 instead of 201), and the content
 * comes from the run (here: `MOCK_RUN_DOCUMENTS`), never from the request.
 */
export interface MockKnowledgeDocument {
  id: string;
  projectId: string;
  projectName: string;
  workflowId: string;
  workflowName: string;
  workflowRunId: string;
  title: string;
  content: string;
  documentType: "markdown" | "text" | "json";
  approvedAt: string;
}

export const MOCK_SEEDED_KNOWLEDGE_TITLE = "Refund policy";
export const MOCK_SEEDED_KNOWLEDGE_CONTENT =
  "# Refund policy\n\nRefunds are possible within 30 days.";
export const MOCK_SEEDED_KNOWLEDGE_RUN_ID = "run-knowledge-seeded";

const SEEDS: MockKnowledgeDocument[] = [
  {
    id: "knowledge-1",
    projectId: MOCK_PRIMARY_PROJECT_ID,
    projectName: "Healthcare Claims Platform",
    workflowId: "workflow-requirements",
    workflowName: "Requirements drafting",
    workflowRunId: MOCK_SEEDED_KNOWLEDGE_RUN_ID,
    title: MOCK_SEEDED_KNOWLEDGE_TITLE,
    content: MOCK_SEEDED_KNOWLEDGE_CONTENT,
    documentType: "markdown",
    approvedAt: "2026-12-14T10:00:00Z",
  },
  {
    id: "knowledge-2",
    projectId: MOCK_PRIMARY_PROJECT_ID,
    projectName: "Healthcare Claims Platform",
    workflowId: "workflow-summary",
    workflowName: "Claims summary",
    workflowRunId: "run-knowledge-summary",
    title: "Quarterly claims summary",
    content: "# Quarterly claims summary\n\nClaims fell by 4%.",
    documentType: "markdown",
    approvedAt: "2026-12-13T10:00:00Z",
  },
];

/** What a run's final document is, for the runs a test approves. Any other run id gets this one. */
export const MOCK_RUN_DOCUMENT = "# Generated plan\n\n- Step one\n- Step two";

let documents: MockKnowledgeDocument[] = [];
/** Statuses the next approvals answer with (a test sets `[500]` to see the failure, then a retry). */
export const mockKnowledgeApproveFailures: number[] = [];
export const mockKnowledgeApproveRequests: unknown[] = [];

export function resetKnowledgeMockDatabase(): void {
  documents = SEEDS.map((seed) => ({ ...seed }));
  mockKnowledgeApproveFailures.length = 0;
  mockKnowledgeApproveRequests.length = 0;
}
resetKnowledgeMockDatabase();

function summary(document: MockKnowledgeDocument) {
  const { content, ...rest } = document;
  return {
    ...rest,
    preview: content
      .replace(/[#>*_`-]/g, " ")
      .replace(/\s+/g, " ")
      .trim(),
  };
}

const sameTitle = (projectId: string, title: string) =>
  documents.some(
    (document) =>
      document.projectId === projectId && document.title.toLowerCase() === title.toLowerCase(),
  );

export const knowledgeHandlers = [
  http.post(`${API_PREFIX}/knowledge/approve`, async ({ request }) => {
    const body = (await request.json()) as {
      projectId: string;
      workflowRunId: string;
      title?: string;
    };
    mockKnowledgeApproveRequests.push(body);
    const failure = mockKnowledgeApproveFailures.shift();
    if (failure) {
      return HttpResponse.json(
        { title: "Internal error", status: failure, code: "internal.error" },
        { status: failure, headers: { "Content-Type": "application/problem+json" } },
      );
    }
    const existing = documents.find((document) => document.workflowRunId === body.workflowRunId);
    if (existing) return HttpResponse.json({ ...existing, alreadySaved: true });
    if (body.title && sameTitle(body.projectId, body.title)) {
      return HttpResponse.json(
        { title: "Conflict", status: 409, code: "knowledge.duplicate_title" },
        { status: 409, headers: { "Content-Type": "application/problem+json" } },
      );
    }
    const created: MockKnowledgeDocument = {
      id: `knowledge-${documents.length + 1}-${body.workflowRunId}`,
      projectId: body.projectId,
      projectName: "Healthcare Claims Platform",
      workflowId: "workflow-requirements",
      workflowName: "Requirements drafting",
      workflowRunId: body.workflowRunId,
      title: body.title ?? "Generated plan",
      content: MOCK_RUN_DOCUMENT,
      documentType: "markdown",
      approvedAt: new Date().toISOString(),
    };
    documents.unshift(created);
    return HttpResponse.json({ ...created, alreadySaved: false }, { status: 201 });
  }),
  http.get(`${API_PREFIX}/knowledge/workflow-runs/:runId`, ({ params }) =>
    HttpResponse.json({
      items: documents.filter((document) => document.workflowRunId === params.runId).map(summary),
    }),
  ),
  http.get(`${API_PREFIX}/knowledge/title-check`, ({ request }) => {
    const query = new URL(request.url).searchParams;
    const projectId = query.get("projectId") ?? "";
    const numbers = documents
      .filter((document) => document.projectId === projectId)
      .map((document) => Number(/^untitled-(\d+)$/i.exec(document.title)?.[1] ?? 0));
    return HttpResponse.json({
      available: !sameTitle(projectId, query.get("title") ?? ""),
      suggestion: `untitled-${Math.max(0, ...numbers) + 1}`,
    });
  }),
  http.get(`${API_PREFIX}/knowledge/:documentId`, ({ params }) => {
    const found = documents.find((document) => document.id === params.documentId);
    return found ? HttpResponse.json(found) : notFoundProblem();
  }),
  http.patch(`${API_PREFIX}/knowledge/:documentId`, async ({ params, request }) => {
    const { title } = (await request.json()) as { title: string };
    const found = documents.find((document) => document.id === params.documentId);
    if (!found) return notFoundProblem();
    if (
      documents.some(
        (document) =>
          document !== found &&
          document.projectId === found.projectId &&
          document.title.toLowerCase() === title.toLowerCase(),
      )
    ) {
      return HttpResponse.json(
        { title: "Conflict", status: 409, code: "knowledge.duplicate_title" },
        { status: 409, headers: { "Content-Type": "application/problem+json" } },
      );
    }
    found.title = title;
    return HttpResponse.json(found);
  }),
  http.delete(`${API_PREFIX}/knowledge/:documentId`, ({ params }) => {
    if (!documents.some((document) => document.id === params.documentId)) return notFoundProblem();
    documents = documents.filter((document) => document.id !== params.documentId);
    return new HttpResponse(null, { status: 204 });
  }),
  http.get(`${API_PREFIX}/knowledge`, ({ request }) => {
    const query = new URL(request.url).searchParams;
    const text = (query.get("q") ?? "").toLowerCase();
    const matches = documents
      .filter(
        (document) => !query.get("projectId") || document.projectId === query.get("projectId"),
      )
      .filter(
        (document) => !query.get("workflowId") || document.workflowId === query.get("workflowId"),
      )
      .filter(
        (document) =>
          !text ||
          document.title.toLowerCase().includes(text) ||
          document.workflowName.toLowerCase().includes(text),
      )
      .sort((first, second) => Date.parse(second.approvedAt) - Date.parse(first.approvedAt));
    const limit = Number(query.get("limit") ?? 20);
    const offset = Number(query.get("cursor") ?? 0);
    const next = offset + limit < matches.length ? String(offset + limit) : null;
    return HttpResponse.json({
      items: matches.slice(offset, offset + limit).map(summary),
      page: { limit, nextCursor: next },
    });
  }),
];
