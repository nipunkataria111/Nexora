import { afterEach, describe, expect, it, vi } from "vitest";
import type { DocumentProgress } from "./documentPipeline";
import {
  createRagDocumentIngestion,
  INGESTION_TIMED_OUT_MESSAGE,
  normalizeSubmittedDocument,
  type RagIngestionOptions,
} from "./ragDocumentIngestion";
import { RAG_BUSY_MESSAGE, RAG_REFUSED_MESSAGE, RAG_UNREACHABLE_MESSAGE } from "./ragClient";

const RAG_URL = "https://rag.example.com";
const PROJECT_ID = "project-1";
const API_KEY = "test-rag-key";
const prd = new File(["prd"], "PRD.pdf", { type: "application/pdf" });
const spec = new File(["spec"], "spec.docx");

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

interface RecordedUpload {
  fileNames: string[];
  projectId: string;
  authorization: string;
  idempotencyKey: string;
}

/**
 * The jsdom test environment cannot send a File through fetch, so requests are answered where
 * they are handed to fetch. `jobStatuses` lists what each job reports on successive polls;
 * `uploadResponses` replaces the upload's answer, one per call, before the normal one.
 */
function stubRag(
  jobStatuses: Record<string, string[]>,
  { uploadStatus = "queued", uploadResponses = [] as Response[] } = {},
) {
  const requests: string[] = [];
  const uploads: RecordedUpload[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = new URL(String(input));
    const headers = (init?.headers ?? {}) as Record<string, string>;
    requests.push(`${init?.method ?? "GET"} ${url.origin}${url.pathname}${url.search}`);
    if (init?.method === "POST") {
      const form = init.body as FormData;
      const files = form.getAll("file") as File[];
      uploads.push({
        fileNames: files.map((file) => file.name),
        projectId: String(form.get("project_id")),
        authorization: headers.Authorization,
        idempotencyKey: headers["Idempotency-Key"],
      });
      const queuedResponse = uploadResponses.shift();
      if (queuedResponse) return queuedResponse;
      const submitted = (file: File) => ({
        document_id: `doc-${file.name}`,
        job_id: `job-${file.name}`,
        status: uploadStatus,
      });
      if (url.pathname.endsWith("/batch")) {
        return jsonResponse(
          {
            project_id: String(form.get("project_id")),
            items: files.map((file, index) => ({
              index,
              filename: file.name,
              outcome: "accepted",
              ...submitted(file),
            })),
          },
          202,
        );
      }
      return jsonResponse(submitted(files[0]), 202);
    }
    const jobId = decodeURIComponent(url.pathname.split("/").pop() ?? "");
    const status = jobStatuses[jobId]?.shift() ?? "running";
    return jsonResponse(
      status === "failed"
        ? { job_id: jobId, status, error: { code: "extract", message: "unreadable PDF" } }
        : { job_id: jobId, status },
    );
  });
  return { requests, uploads };
}

const noWait = (_delayMs: number, signal: AbortSignal) =>
  signal.aborted ? Promise.reject(signal.reason) : Promise.resolve();

function createIngestion(options: Partial<RagIngestionOptions> = {}) {
  return createRagDocumentIngestion({
    ragApiBaseUrl: RAG_URL,
    getApiKey: () => Promise.resolve(API_KEY),
    forgetApiKey: () => undefined,
    sleep: noWait,
    ...options,
  });
}

const ingestPrd = (ingestion: ReturnType<typeof createIngestion>) =>
  ingestion.ingest({ projectId: PROJECT_ID, files: [prd] }, new AbortController().signal);

afterEach(() => vi.restoreAllMocks());

describe("RAG document ingestion", () => {
  it("uploads several files in one batch request with the key, and waits until each job has succeeded", async () => {
    const { requests, uploads } = stubRag({
      "job-PRD.pdf": ["running", "Succeeded"],
      "job-spec.docx": ["completed"],
    });
    const sleep = vi.fn(noWait);

    const documents = await createIngestion({ sleep }).ingest(
      { projectId: PROJECT_ID, files: [prd, spec] },
      new AbortController().signal,
    );

    expect(documents).toEqual([
      { id: "doc-PRD.pdf", fileName: "PRD.pdf" },
      { id: "doc-spec.docx", fileName: "spec.docx" },
    ]);
    expect(uploads).toEqual([
      expect.objectContaining({
        fileNames: ["PRD.pdf", "spec.docx"],
        projectId: PROJECT_ID,
        authorization: `Bearer ${API_KEY}`,
      }),
    ]);
    expect(uploads[0].idempotencyKey).toBeTruthy();
    expect(requests.filter((request) => request.startsWith("POST"))).toEqual([
      `POST ${RAG_URL}/v1/documents/batch`,
    ]);
    expect(
      requests.filter((request) => request === `GET ${RAG_URL}/v1/jobs/job-PRD.pdf`),
    ).toHaveLength(2);
    expect(requests.filter((request) => request.endsWith("/v1/jobs/job-spec.docx"))).toHaveLength(
      1,
    );
    expect(sleep).toHaveBeenCalledTimes(1);
  });

  it("uploads a single file with the single-document endpoint", async () => {
    const { requests, uploads } = stubRag({ "job-PRD.pdf": ["succeeded"] });

    await ingestPrd(createIngestion());

    expect(uploads).toEqual([expect.objectContaining({ fileNames: ["PRD.pdf"] })]);
    expect(requests).toContain(`POST ${RAG_URL}/v1/documents`);
  });

  it("names every file the batch rejected and why, and follows no jobs", async () => {
    const { requests } = stubRag(
      {},
      {
        uploadResponses: [
          jsonResponse(
            {
              project_id: PROJECT_ID,
              items: [
                {
                  index: 0,
                  filename: "PRD.pdf",
                  outcome: "accepted",
                  document_id: "d",
                  job_id: "j",
                  status: "queued",
                },
                {
                  index: 1,
                  filename: "spec.docx",
                  outcome: "rejected",
                  error: { code: "unsupported_media_type", message: "not a DOCX file" },
                },
              ],
            },
            207,
          ),
        ],
      },
    );

    await expect(
      createIngestion().ingest(
        { projectId: PROJECT_ID, files: [prd, spec] },
        new AbortController().signal,
      ),
    ).rejects.toThrow("spec.docx couldn't be processed (not a DOCX file).");
    expect(requests.some((request) => request.includes("/jobs/"))).toBe(false);
  });

  it("explains a batch in which every file was rejected", async () => {
    stubRag(
      {},
      {
        uploadResponses: [
          jsonResponse(
            {
              project_id: PROJECT_ID,
              items: [
                {
                  index: 0,
                  filename: "PRD.pdf",
                  outcome: "rejected",
                  error: { code: "too_large", message: "over 50 MB" },
                },
                {
                  index: 1,
                  filename: "spec.docx",
                  outcome: "rejected",
                  error: { code: "empty", message: "empty file" },
                },
              ],
            },
            422,
          ),
        ],
      },
    );

    await expect(
      createIngestion().ingest(
        { projectId: PROJECT_ID, files: [prd, spec] },
        new AbortController().signal,
      ),
    ).rejects.toThrow(
      "PRD.pdf couldn't be processed (over 50 MB). spec.docx couldn't be processed (empty file).",
    );
  });

  it("skips polling when the upload is already indexed (a duplicate)", async () => {
    const { requests } = stubRag({}, { uploadStatus: "succeeded" });

    await ingestPrd(createIngestion());

    expect(requests.some((request) => request.includes("/jobs/"))).toBe(false);
  });

  it("names the file that couldn't be processed and why", async () => {
    stubRag({ "job-PRD.pdf": ["failed"], "job-spec.docx": ["running", "running"] });

    await expect(
      createIngestion().ingest(
        { projectId: PROJECT_ID, files: [prd, spec] },
        new AbortController().signal,
      ),
    ).rejects.toThrow("PRD.pdf couldn't be processed (unreadable PDF).");
  });

  it("gives up once the deadline has passed", async () => {
    stubRag({ "job-PRD.pdf": ["running", "running", "running"] });
    let currentTime = 0;
    const ingestion = createIngestion({
      deadlineMs: 5_000,
      now: () => currentTime,
      sleep: (delayMs, signal) => {
        currentTime += delayMs;
        return noWait(delayMs, signal);
      },
    });

    await expect(ingestPrd(ingestion)).rejects.toThrow(`PRD.pdf: ${INGESTION_TIMED_OUT_MESSAGE}`);
  });

  it("fetches the key again once when RAG refuses it, as the same upload", async () => {
    const { uploads } = stubRag(
      {},
      { uploadStatus: "succeeded", uploadResponses: [jsonResponse({}, 401)] },
    );
    const keys = ["stale-key", "fresh-key"];
    const forgetApiKey = vi.fn();

    const documents = await ingestPrd(
      createIngestion({
        getApiKey: () => Promise.resolve(keys[0]),
        forgetApiKey: () => {
          forgetApiKey();
          keys.shift();
        },
      }),
    );

    expect(documents).toEqual([{ id: "doc-PRD.pdf", fileName: "PRD.pdf" }]);
    expect(forgetApiKey).toHaveBeenCalledTimes(1);
    expect(uploads.map((upload) => upload.authorization)).toEqual([
      "Bearer stale-key",
      "Bearer fresh-key",
    ]);
    expect(uploads[1].idempotencyKey).toBe(uploads[0].idempotencyKey);
  });

  it("stops when RAG refuses the key twice, without revealing the key", async () => {
    stubRag({}, { uploadResponses: [jsonResponse({}, 403), jsonResponse({}, 403)] });

    const failure = ingestPrd(createIngestion());

    await expect(failure).rejects.toThrow(RAG_REFUSED_MESSAGE);
    await expect(failure).rejects.toMatchObject({ code: "UPSTREAM_REJECTED" });
    await expect(failure).rejects.not.toThrow(API_KEY);
  });

  it.each([
    [413, "PRD.pdf is too large."],
    [415, "PRD.pdf isn't a PDF or Word document."],
    [429, RAG_BUSY_MESSAGE],
    [503, RAG_BUSY_MESSAGE],
  ])("explains a %i from RAG", async (status, message) => {
    stubRag({}, { uploadResponses: [jsonResponse({}, status)] });

    await expect(ingestPrd(createIngestion())).rejects.toThrow(message);
  });

  it("passes on the reason in RAG's error envelope", async () => {
    stubRag(
      {},
      {
        uploadResponses: [
          jsonResponse({ error: { code: "PROJECT_MISMATCH", message: "wrong project" } }, 409),
        ],
      },
    );

    await expect(ingestPrd(createIngestion())).rejects.toThrow(
      "PRD.pdf couldn't be processed (wrong project).",
    );
  });

  it("reports an unreachable RAG API as a network error", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));

    await expect(ingestPrd(createIngestion())).rejects.toMatchObject({
      code: "NETWORK_ERROR",
      message: RAG_UNREACHABLE_MESSAGE,
    });
  });

  it("stops at once when the caller aborts", async () => {
    stubRag({ "job-PRD.pdf": ["running", "running", "running"] });
    const controller = new AbortController();
    const ingestion = createIngestion({
      sleep: (delayMs, signal) => {
        controller.abort(new Error("New chat"));
        return noWait(delayMs, signal);
      },
    });

    await expect(
      ingestion.ingest({ projectId: PROJECT_ID, files: [prd] }, controller.signal),
    ).rejects.toThrow("New chat");
  });
});

describe("RAG job completion and progress", () => {
  /** The upload is queued as job-1, which then answers with `jobResponses` in turn. */
  function stubJob(jobResponses: Array<Record<string, unknown>>) {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      if (init?.method === "POST") {
        return jsonResponse({ document_id: "doc-1", job_id: "job-1", status: "queued" }, 202);
      }
      return jsonResponse({ job_id: "job-1", ...(jobResponses.shift() ?? { status: "running" }) });
    });
  }

  it("treats a job as done once it has finished, whatever its status is called", async () => {
    stubJob([{ status: "running" }, { status: "ok", finished_at: "2026-11-10T10:00:00Z" }]);

    await expect(ingestPrd(createIngestion())).resolves.toEqual([
      { id: "doc-1", fileName: "PRD.pdf" },
    ]);
  });

  it("treats a finished job with an error as failed", async () => {
    stubJob([
      {
        status: "ok",
        finished_at: "2026-11-10T10:00:00Z",
        error: { code: "extract", message: "encrypted PDF" },
      },
    ]);

    await expect(ingestPrd(createIngestion())).rejects.toThrow(
      "PRD.pdf couldn't be processed (encrypted PDF).",
    );
  });

  it.each([
    ["succeeded_with_warnings", "resolves"],
    ["COMPLETED", "resolves"],
    ["partially_failed", "rejects"],
  ] as const)("reads the status %s by its meaning", async (status, outcome) => {
    stubJob([{ status }]);

    const ingestion = ingestPrd(createIngestion());

    if (outcome === "resolves") await expect(ingestion).resolves.toHaveLength(1);
    else await expect(ingestion).rejects.toThrow("PRD.pdf couldn't be processed");
  });

  it("reports every stage, and the document's phase, after the upload and on every poll", async () => {
    stubJob([
      {
        status: "running",
        stages: [
          { stage: "extract", status: "succeeded", started_at: "t1" },
          { stage: "chunk", status: "running", started_at: "t2" },
          { stage: "embed", status: "pending", started_at: null },
        ],
      },
      { status: "succeeded", stages: [{ stage: "embed", status: "succeeded", started_at: "t3" }] },
    ]);
    const onProgress = vi.fn();

    await createIngestion().ingest(
      { projectId: PROJECT_ID, files: [prd] },
      new AbortController().signal,
      onProgress,
    );

    const size = prd.size;
    expect(onProgress.mock.calls.map(([progress]) => progress)).toEqual([
      { fileName: "PRD.pdf", sizeBytes: size, phase: "uploading", stages: [] },
      { fileName: "PRD.pdf", sizeBytes: size, phase: "queued", stages: [] },
      {
        fileName: "PRD.pdf",
        sizeBytes: size,
        phase: "processing",
        stages: [
          { name: "extract", state: "done" },
          { name: "chunk", state: "active" },
          { name: "embed", state: "waiting" },
        ],
      },
      // Once the job succeeded, every stage it lists is done.
      {
        fileName: "PRD.pdf",
        sizeBytes: size,
        phase: "ready",
        stages: [{ name: "embed", state: "done" }],
      },
    ]);
  });
});

describe("RAG job stages", () => {
  it("counts skipped and finished stages as done, and the running one as at work", async () => {
    const stage = (name: string, status: string, startedAt: string | null) => ({
      stage: name,
      status,
      attempt: 1,
      started_at: startedAt,
    });
    const jobs = [
      [stage("fetch", "skipped", "t1"), stage("validate", "running", "t2")],
      [
        stage("fetch", "skipped", "t1"),
        stage("validate", "succeeded", "t2"),
        stage("classify", "succeeded", "t3"),
        stage("extract", "running", "t4"),
        stage("chunk", "pending", null),
      ],
    ];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      if (init?.method === "POST") {
        return jsonResponse({ document_id: "doc-1", job_id: "job-1", status: "queued" }, 202);
      }
      const stages = jobs.shift();
      return stages
        ? jsonResponse({ job_id: "job-1", status: "running", finished_at: null, stages })
        : jsonResponse({ job_id: "job-1", status: "running", finished_at: "t9", stages: [] });
    });
    const onProgress = vi.fn();

    await createIngestion().ingest(
      { projectId: PROJECT_ID, files: [prd] },
      new AbortController().signal,
      onProgress,
    );

    const reported = onProgress.mock.calls.map(([progress]) => progress as DocumentProgress);
    expect(reported.map((progress) => progress.phase)).toEqual([
      "uploading",
      "queued",
      "processing",
      "processing",
      "ready",
    ]);
    expect(reported[3].stages).toEqual([
      { name: "fetch", state: "done" },
      { name: "validate", state: "done" },
      { name: "classify", state: "done" },
      { name: "extract", state: "active" },
      { name: "chunk", state: "waiting" },
    ]);
  });
});

describe("normalizeSubmittedDocument", () => {
  it("reads RAG's upload response", () => {
    expect(normalizeSubmittedDocument({ document_id: "d", job_id: "j", status: "queued" })).toEqual(
      { documentId: "d", jobId: "j", status: "queued" },
    );
  });

  it("rejects an upload response it can't follow", () => {
    expect(() => normalizeSubmittedDocument({ job_id: "j" })).toThrow(
      "Received an invalid document upload response.",
    );
    expect(() => normalizeSubmittedDocument({ document_id: "d", status: "queued" })).toThrow();
  });
});
