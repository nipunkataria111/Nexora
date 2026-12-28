import { AppError } from "../../../errors";
import { abortableSleep } from "../../../utils/abortableSleep";
import { asString, isObject } from "../../../utils/guards";
import type {
  DocumentIngestionService,
  DocumentProgress,
  DocumentProgressListener,
  DocumentReference,
  DocumentStage,
  DocumentStageState,
} from "./documentPipeline";
import { createRagClient, readErrorReason, type RagClientOptions } from "./ragClient";

/**
 * Ingestion straight into the RAG API, scoped to the project:
 * - `POST {rag}/v1/documents`, multipart `file` + `project_id` → `SubmitResponse`
 *   (`document_id`, `job_id`, `status`), for one file.
 * - `POST {rag}/v1/documents/batch`, the same with one `file` part per file →
 *   `BatchSubmitResponse` (`items[]`: `filename`, `outcome`, the ids and job, or `error`).
 * - `GET {rag}/v1/jobs/{job_id}` → `JobResponse` (`status`, `error: { code, message }`).
 * Both go through the RAG client (`ragClient.ts`), which adds the key.
 */

export const INGESTION_POLL_INTERVAL_MS = 2_000;
/** Large documents can take minutes; past this the run isn't started. */
export const INGESTION_DEADLINE_MS = 15 * 60_000;

export const INGESTION_TIMED_OUT_MESSAGE = "Processing took too long. Try again later.";
type JobPhase = "in_progress" | "succeeded" | "failed";

/**
 * RAG doesn't document its status values, so they are read by meaning ("succeeded",
 * "completed_with_warnings", "partially_failed"...). Anything else is still in progress.
 */
const FAILED_STATUS = /fail|error|cancel|abort|reject|unsuccess/i;
const SUCCEEDED_STATUS =
  /(succeeded|success|complete|completed|finished|done|indexed|ready|processed|published)(?![a-z])/i;

function toJobPhase(status: string): JobPhase {
  if (FAILED_STATUS.test(status)) return "failed";
  if (SUCCEEDED_STATUS.test(status)) return "succeeded";
  return "in_progress";
}

/**
 * A job is over once it has `finished_at`, whatever its status is called: with an `error` it
 * failed, otherwise it succeeded. Before that, its status decides.
 */
function readJobPhase(record: Record<string, unknown>): JobPhase {
  const phase = toJobPhase(asString(record.status));
  if (phase !== "in_progress" || !asString(record.finished_at)) return phase;
  return isObject(record.error) ? "failed" : "succeeded";
}

/** A stage that is working right now (not waiting, skipped or over). */
const ACTIVE_STAGE_STATUS = /running|progress|processing|started|active/i;
const SKIPPED_STAGE_STATUS = /skip/i;

function toStageState(status: string): DocumentStageState {
  if (FAILED_STATUS.test(status)) return "failed";
  if (SUCCEEDED_STATUS.test(status) || SKIPPED_STAGE_STATUS.test(status)) return "done";
  if (ACTIVE_STAGE_STATUS.test(status)) return "active";
  return "waiting";
}

/**
 * Where the job is, for the person: its stages in order (all done once the job succeeded, whatever
 * the last poll listed), and its phase. A job counts as processing once any stage has started.
 */
function readJobProgress(
  file: File,
  record: Record<string, unknown>,
  phase: JobPhase,
): DocumentProgress {
  const stages = (Array.isArray(record.stages) ? record.stages.filter(isObject) : [])
    .map((stage) => ({
      name: asString(stage.stage),
      state: phase === "succeeded" ? "done" : toStageState(asString(stage.status)),
    }))
    .filter((stage): stage is DocumentStage => stage.name !== "");
  const hasStarted = stages.some((stage) => stage.state !== "waiting");
  return {
    fileName: file.name,
    sizeBytes: file.size,
    phase:
      phase === "succeeded"
        ? "ready"
        : phase === "failed"
          ? "failed"
          : hasStarted
            ? "processing"
            : "queued",
    stages,
  };
}

interface SubmittedDocument {
  documentId: string;
  jobId: string;
  status: string;
}

export function normalizeSubmittedDocument(payload: unknown): SubmittedDocument {
  const record = isObject(payload) ? payload : {};
  const submitted = {
    documentId: asString(record.document_id),
    jobId: asString(record.job_id),
    status: asString(record.status),
  };
  if (!submitted.documentId || (!submitted.jobId && toJobPhase(submitted.status) !== "succeeded")) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid document upload response.");
  }
  return submitted;
}

/** "PRD.pdf couldn't be processed (reason)." for each rejected item of a batch, or "" when none. */
function describeRejectedItems(items: readonly Record<string, unknown>[]): string {
  return items
    .filter((item) => asString(item.outcome) !== "accepted")
    .map((item) => {
      const reason = readErrorReason(item);
      return `${asString(item.filename) || "A document"} couldn't be processed${reason ? ` (${reason})` : ""}.`;
    })
    .join(" ");
}

function readBatchItems(payload: unknown): Record<string, unknown>[] {
  return isObject(payload) && Array.isArray(payload.items) ? payload.items.filter(isObject) : [];
}

/**
 * `BatchSubmitResponse` → one submission per file, in the files' order. Items are matched by file
 * name, else by position. Any rejected file fails the whole upload (the run won't start without
 * it), naming every rejected file and why.
 */
export function normalizeBatchSubmission(
  payload: unknown,
  files: readonly File[],
): SubmittedDocument[] {
  const items = readBatchItems(payload);
  const rejections = describeRejectedItems(items);
  if (rejections) throw new AppError("VALIDATION_ERROR", rejections);
  const unmatched = [...items];
  return files.map((file) => {
    const byName = unmatched.findIndex((item) => asString(item.filename) === file.name);
    const [item] = unmatched.splice(byName === -1 ? 0 : byName, 1);
    if (!item) throw new AppError("UNKNOWN_ERROR", "Received an invalid document upload response.");
    return normalizeSubmittedDocument(item);
  });
}

/** A batch the RAG API refused as a whole, or with every file rejected (the body lists why). */
function describeBatchFailure(status: number, payload: unknown): AppError {
  const details = { status };
  const rejections = describeRejectedItems(readBatchItems(payload));
  if (rejections) return new AppError("VALIDATION_ERROR", rejections, details);
  if (status === 413) {
    return new AppError(
      "VALIDATION_ERROR",
      "The documents are too large to upload together.",
      details,
    );
  }
  if (status === 415) {
    return new AppError(
      "VALIDATION_ERROR",
      "Only PDF and Word documents can be attached.",
      details,
    );
  }
  const reason = readErrorReason(payload);
  return new AppError(
    status >= 500 ? "SERVER_ERROR" : "UNKNOWN_ERROR",
    `The documents couldn't be uploaded${reason ? ` (${reason})` : ""}.`,
    details,
  );
}

function describeUploadFailure(fileName: string) {
  return (status: number, payload: unknown): AppError => {
    const details = { status };
    if (status === 413)
      return new AppError("VALIDATION_ERROR", `${fileName} is too large.`, details);
    if (status === 415) {
      return new AppError("VALIDATION_ERROR", `${fileName} isn't a PDF or Word document.`, details);
    }
    const reason = readErrorReason(payload);
    return new AppError(
      status >= 500 ? "SERVER_ERROR" : "UNKNOWN_ERROR",
      `${fileName} couldn't be processed${reason ? ` (${reason})` : ""}.`,
      details,
    );
  };
}

export interface RagIngestionOptions extends RagClientOptions {
  pollIntervalMs?: number;
  deadlineMs?: number;
  /** Replaceable so tests need not wait in real time; rejects when `signal` aborts. */
  sleep?: (delayMs: number, signal: AbortSignal) => Promise<void>;
  now?: () => number;
}

export function createRagDocumentIngestion({
  pollIntervalMs = INGESTION_POLL_INTERVAL_MS,
  deadlineMs = INGESTION_DEADLINE_MS,
  sleep = abortableSleep,
  now = Date.now,
  ...clientOptions
}: RagIngestionOptions): DocumentIngestionService {
  const ragRequest = createRagClient(clientOptions);

  async function waitForJob(
    file: File,
    jobId: string,
    signal: AbortSignal,
    onProgress: DocumentProgressListener,
  ) {
    const deadline = now() + deadlineMs;
    for (;;) {
      const payload = await ragRequest(
        `/v1/jobs/${encodeURIComponent(jobId)}`,
        {},
        describeUploadFailure(file.name),
        signal,
      );
      const record = isObject(payload) ? payload : {};
      const phase = readJobPhase(record);
      onProgress(readJobProgress(file, record, phase));
      if (phase === "succeeded") return;
      if (phase === "failed") {
        const reason = readErrorReason(record);
        throw new AppError(
          "UNKNOWN_ERROR",
          `${file.name} couldn't be processed${reason ? ` (${reason})` : ""}.`,
        );
      }
      if (now() >= deadline) {
        throw new AppError("UNKNOWN_ERROR", `${file.name}: ${INGESTION_TIMED_OUT_MESSAGE}`);
      }
      await sleep(pollIntervalMs, signal);
    }
  }

  /**
   * One upload request: `POST /v1/documents` for a single file, `POST /v1/documents/batch`
   * (repeated `file` parts) for several. Never retried by the caller; the key makes RAG treat a
   * repeated request (e.g. after a refused key) as the same upload instead of a second version.
   */
  async function submitFiles(
    projectId: string,
    files: readonly File[],
    signal: AbortSignal,
  ): Promise<SubmittedDocument[]> {
    const form = new FormData();
    files.forEach((file) => form.append("file", file, file.name));
    form.append("project_id", projectId);
    const request = {
      method: "POST",
      body: form,
      headers: { "Idempotency-Key": crypto.randomUUID() },
    };
    if (files.length === 1) {
      const [file] = files;
      const payload = await ragRequest(
        "/v1/documents",
        request,
        describeUploadFailure(file.name),
        signal,
      );
      return [normalizeSubmittedDocument(payload)];
    }
    const payload = await ragRequest("/v1/documents/batch", request, describeBatchFailure, signal);
    return normalizeBatchSubmission(payload, files);
  }

  async function followSubmission(
    file: File,
    submitted: SubmittedDocument,
    signal: AbortSignal,
    onProgress: DocumentProgressListener,
  ): Promise<DocumentReference> {
    const isReady = toJobPhase(submitted.status) === "succeeded";
    onProgress({
      fileName: file.name,
      sizeBytes: file.size,
      phase: isReady ? "ready" : "queued",
      stages: [],
    });
    if (!isReady) {
      await waitForJob(file, submitted.jobId, signal, onProgress);
    }
    return { id: submitted.documentId, fileName: file.name };
  }

  return {
    // All files go up in one request; their jobs are then followed in parallel. The first failure
    // stops the others, since the run won't start anyway.
    async ingest({ projectId, files }, signal, onProgress = () => undefined) {
      if (files.length === 0) return [];
      const batch = new AbortController();
      const abortBatch = () => batch.abort(signal.reason);
      signal.addEventListener("abort", abortBatch, { once: true });
      try {
        files.forEach((file) =>
          onProgress({ fileName: file.name, sizeBytes: file.size, phase: "uploading", stages: [] }),
        );
        const submissions = await submitFiles(projectId, files, batch.signal);
        return await Promise.all(
          files.map((file, index) =>
            followSubmission(file, submissions[index], batch.signal, onProgress).catch(
              (thrownError: unknown) => {
                batch.abort();
                throw thrownError;
              },
            ),
          ),
        );
      } finally {
        signal.removeEventListener("abort", abortBatch);
      }
    },
  };
}
