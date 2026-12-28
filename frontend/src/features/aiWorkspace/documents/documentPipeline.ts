import { AppError, toAppError } from "../../../errors";

/**
 * Document-to-workflow pipeline:
 * 1. Attached documents are ingested into the RAG service; nothing goes on until every one of
 *    them is indexed.
 * 2. The run starts with the message as its instruction, followed by the documents' ids. The
 *    agents read the documents themselves, if their own configuration maps a RAG search tool and
 *    their skill chooses to use it; the browser never queries them, and the documents are never
 *    sent with the run.
 * Later messages in the conversation run the workflow again with the same documents listed.
 *
 * Ingestion is a port so the pipeline doesn't know where the service lives. The registered
 * adapter (`ragDocumentIngestion.ts`) calls the RAG API under the run's project.
 */

/** A document the ingestion service has processed and indexed. */
export interface DocumentReference {
  id: string;
  fileName: string;
}

export interface DocumentIngestionRequest {
  projectId: string;
  files: readonly File[];
}

/** Where one file's ingestion has got to, as the service reports it (e.g. stage "chunk", "running"). */
/** Where a document is in its preparation for the agents. */
export type DocumentPhase = "uploading" | "queued" | "processing" | "ready" | "failed";

export type DocumentStageState = "done" | "active" | "waiting" | "failed";

/** One of the service's processing stages (e.g. "extract", "chunk", "embed"). */
export interface DocumentStage {
  /** As the service names it; shown humanised. */
  name: string;
  state: DocumentStageState;
}

export interface DocumentProgress {
  fileName: string;
  /** The file's size, or null when not known. */
  sizeBytes: number | null;
  phase: DocumentPhase;
  /** The service's stages in order, as it last reported them; empty until it names them. */
  stages: DocumentStage[];
}

export type DocumentProgressListener = (progress: DocumentProgress) => void;

export interface DocumentIngestionService {
  /**
   * Submits the files and resolves with a reference for each once processing and indexing have
   * finished. Rejects if any file could not be ingested, so a resolved call means "retrievable".
   */
  ingest(
    request: DocumentIngestionRequest,
    signal: AbortSignal,
    onProgress?: DocumentProgressListener,
  ): Promise<DocumentReference[]>;
}

export interface DocumentServices {
  ingestion: DocumentIngestionService;
}

export const DOCUMENT_SERVICES_UNAVAILABLE_MESSAGE =
  "Attached documents can't be processed yet: the document services aren't available.";
export const INCOMPLETE_INGESTION_MESSAGE =
  "Not every attached document was processed, so the workflow was not run.";

/** Adds which step failed to an error from a service, keeping its code so retry rules still apply. */
function withStageContext(stage: string, thrownError: unknown): AppError {
  const error = toAppError(thrownError);
  return new AppError(error.code, `${stage}: ${error.message}`, error, error.fieldErrors);
}

/**
 * The instruction the run gets: the person's request as they wrote it, then the attached
 * documents' names and ids, so the agents can find them with their `rag_search` tool. Nothing
 * else is added: how the agents use the documents is up to their own skills.
 */
export function buildDocumentInstruction(
  instruction: string,
  documents: readonly DocumentReference[],
): string {
  if (documents.length === 0) return instruction;
  const documentLines = documents.map(
    (document) => `- ${document.fileName} (document_id: ${document.id})`,
  );
  return [instruction, "", "Attached documents:", ...documentLines].join("\n");
}

export interface IngestDocumentsInput extends DocumentIngestionRequest {
  /** Null when the document services are not available. */
  services: DocumentServices | null;
  signal: AbortSignal;
  onProgress?: DocumentProgressListener;
}

/**
 * Ingests the files and waits until all of them are indexed. Every failure (unavailable service,
 * a file that couldn't be processed) is thrown, so uploaded documents are never silently left
 * out of a run.
 */
export async function ingestDocuments({
  projectId,
  files,
  services,
  signal,
  onProgress,
}: IngestDocumentsInput): Promise<DocumentReference[]> {
  if (!services) throw new AppError("UNKNOWN_ERROR", DOCUMENT_SERVICES_UNAVAILABLE_MESSAGE);

  let documents: DocumentReference[];
  try {
    documents = await services.ingestion.ingest({ projectId, files }, signal, onProgress);
  } catch (thrownError) {
    if (signal.aborted) throw thrownError;
    throw withStageContext("Your documents couldn't be processed", thrownError);
  }
  if (documents.length < files.length) {
    throw new AppError("UNKNOWN_ERROR", INCOMPLETE_INGESTION_MESSAGE);
  }
  return documents;
}
