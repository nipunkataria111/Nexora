import { delay, http, HttpResponse } from "msw";
import { readRagApiBaseUrl } from "../../features/tools/ragSearchTool";
import { MOCK_PRIMARY_PROJECT_ID } from "./projectsMockData";

/**
 * The RAG API's endpoints the browser calls (`/v1/documents` to upload, list and delete,
 * `/v1/jobs/{job_id}`), and the
 * stand-in key the mock backend hands out (`GET /auth/rag-api-key`). A job moves through its stages, one per
 * poll, then succeeds, so the workspace shows each stage before the run starts.
 */
export const MOCK_RAG_API_KEY = "mock-rag-api-key";

interface MockIngestionJob {
  projectId: string;
  documentId: string;
  pollCount: number;
}

/** A document as RAG's `DocumentResponse` describes it, plus the project it belongs to. */
interface MockDocument {
  projectId: string;
  response: Record<string, unknown>;
}

export const MOCK_READY_DOCUMENT_ID = "11111111-1111-4111-8111-111111111111";
export const MOCK_READY_DOCUMENT_NAME = "Claims Platform PRD.pdf";
export const MOCK_PROCESSING_DOCUMENT_ID = "22222222-2222-4222-8222-222222222222";
export const MOCK_PROCESSING_DOCUMENT_NAME = "Eligibility Rules.docx";

function buildMockDocument(
  projectId: string,
  documentId: string,
  displayName: string,
  status: string,
  createdAt: string,
): MockDocument {
  return {
    projectId,
    response: {
      document_id: documentId,
      project_id: projectId,
      source_key: displayName,
      display_name: displayName,
      created_at: createdAt,
      deleted_at: null,
      current_version_no: 1,
      versions: [
        {
          version_no: 1,
          version_id: crypto.randomUUID(),
          status,
          content_sha256: "0".repeat(64),
          created_at: createdAt,
          ingested_at: status === "ready" ? createdAt : null,
        },
      ],
    },
  };
}

function seedMockDocuments(): Map<string, MockDocument> {
  return new Map(
    [
      buildMockDocument(
        MOCK_PRIMARY_PROJECT_ID,
        MOCK_READY_DOCUMENT_ID,
        MOCK_READY_DOCUMENT_NAME,
        "ready",
        "2026-10-13T09:42:00Z",
      ),
      buildMockDocument(
        MOCK_PRIMARY_PROJECT_ID,
        MOCK_PROCESSING_DOCUMENT_ID,
        MOCK_PROCESSING_DOCUMENT_NAME,
        "processing",
        "2026-10-14T11:05:00Z",
      ),
    ].map((document) => [String(document.response.document_id), document]),
  );
}

let jobsById = new Map<string, MockIngestionJob>();
let documentsById = seedMockDocuments();

export function resetRagMockDatabase(): void {
  jobsById = new Map();
  documentsById = seedMockDocuments();
}

/** RAG's `ErrorEnvelope`. */
function ragError(status: number, code: string, message: string) {
  return HttpResponse.json({ error: { code, message, request_id: "mock-request" } }, { status });
}

function isAuthorized(request: Request): boolean {
  return request.headers.get("Authorization") === `Bearer ${MOCK_RAG_API_KEY}`;
}

const RAG_BASE_URL = readRagApiBaseUrl() || "*";

/** A job runs these stages, one more per poll, then succeeds. */
const MOCK_STAGES = ["extract", "chunk", "embed"];

/** Queues one document's ingestion job, as `SubmitResponse` describes it. */
function submitMockDocument(projectId: string, fileName: string) {
  const jobId = crypto.randomUUID();
  const documentId = crypto.randomUUID();
  jobsById.set(jobId, { projectId, documentId, pollCount: 0 });
  documentsById.set(
    documentId,
    buildMockDocument(projectId, documentId, fileName, "queued", new Date().toISOString()),
  );
  return {
    document_id: documentId,
    version_id: crypto.randomUUID(),
    version_no: 1,
    job_id: jobId,
    status: "queued",
    status_url: `/v1/jobs/${jobId}`,
  };
}

export const ragHandlers = [
  http.get(`${RAG_BASE_URL}/v1/documents`, ({ request }) => {
    if (!isAuthorized(request)) return ragError(401, "UNAUTHORIZED", "Invalid API key.");
    const projectId = new URL(request.url).searchParams.get("project_id");
    const items = [...documentsById.values()]
      .filter((document) => !projectId || document.projectId === projectId)
      .map((document) => document.response);
    return HttpResponse.json({ items, next_cursor: null });
  }),

  http.delete(`${RAG_BASE_URL}/v1/documents/:documentId`, ({ params, request }) => {
    if (!isAuthorized(request)) return ragError(401, "UNAUTHORIZED", "Invalid API key.");
    const projectId = new URL(request.url).searchParams.get("project_id");
    const document = documentsById.get(String(params.documentId));
    if (!document || (projectId && document.projectId !== projectId)) {
      return ragError(404, "NOT_FOUND", "Document not found.");
    }
    documentsById.delete(String(params.documentId));
    return new HttpResponse(null, { status: 204 });
  }),

  http.post(`${RAG_BASE_URL}/v1/documents`, async ({ request }) => {
    if (!isAuthorized(request)) return ragError(401, "UNAUTHORIZED", "Invalid API key.");
    const form = await request.formData();
    const file = form.get("file");
    const projectId = form.get("project_id");
    if (!(file instanceof File) || typeof projectId !== "string" || !projectId) {
      return ragError(422, "VALIDATION_ERROR", "file and project_id are required.");
    }
    await delay(300);
    return HttpResponse.json(
      { ...submitMockDocument(projectId, file.name), project_id: projectId },
      { status: 202 },
    );
  }),

  http.post(`${RAG_BASE_URL}/v1/documents/batch`, async ({ request }) => {
    if (!isAuthorized(request)) return ragError(401, "UNAUTHORIZED", "Invalid API key.");
    const form = await request.formData();
    const files = form.getAll("file").filter((file): file is File => file instanceof File);
    const projectId = form.get("project_id");
    if (files.length === 0 || typeof projectId !== "string" || !projectId) {
      return ragError(422, "VALIDATION_ERROR", "file and project_id are required.");
    }
    await delay(300);
    return HttpResponse.json(
      {
        project_id: projectId,
        summary: { submitted: files.length, accepted: files.length, rejected: 0 },
        items: files.map((file, index) => ({
          index,
          filename: file.name,
          outcome: "accepted",
          ...submitMockDocument(projectId, file.name),
          error: null,
        })),
      },
      { status: 202 },
    );
  }),

  http.get(`${RAG_BASE_URL}/v1/jobs/:jobId`, async ({ params, request }) => {
    if (!isAuthorized(request)) return ragError(401, "UNAUTHORIZED", "Invalid API key.");
    const job = jobsById.get(String(params.jobId));
    if (!job) return ragError(404, "NOT_FOUND", "Job not found.");
    await delay(800);
    job.pollCount += 1;
    const finished = job.pollCount > MOCK_STAGES.length;
    return HttpResponse.json({
      job_id: params.jobId,
      job_type: "ingest",
      status: finished ? "succeeded" : "running",
      document_id: job.documentId,
      finished_at: finished ? new Date().toISOString() : null,
      stages: MOCK_STAGES.map((stage, index) => ({
        stage,
        status: index < job.pollCount - 1 || finished ? "succeeded" : "running",
        attempt: 1,
        started_at: index < job.pollCount ? new Date().toISOString() : null,
      })),
    });
  }),
];
