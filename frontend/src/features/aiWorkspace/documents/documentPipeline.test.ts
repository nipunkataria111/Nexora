import { describe, expect, it, vi } from "vitest";
import { AppError } from "../../../errors";
import {
  buildDocumentInstruction,
  DOCUMENT_SERVICES_UNAVAILABLE_MESSAGE,
  INCOMPLETE_INGESTION_MESSAGE,
  ingestDocuments,
  type DocumentReference,
  type DocumentServices,
} from "./documentPipeline";

const prd = new File(["prd"], "PRD.pdf", { type: "application/pdf" });
const notes = new File(["notes"], "notes.docx");
const PROJECT_ID = "project-1";
const signal = () => new AbortController().signal;

function referencesFor(files: readonly File[]): DocumentReference[] {
  return files.map((file, index) => ({ id: `doc-${index}`, fileName: file.name }));
}

function buildServices(
  ingest: DocumentServices["ingestion"]["ingest"] = ({ files }) =>
    Promise.resolve(referencesFor(files)),
): DocumentServices {
  return {
    ingestion: { ingest: vi.fn(ingest) },
  };
}

describe("ingestDocuments", () => {
  it("ingests every file in the project and returns their references", async () => {
    const services = buildServices();
    const onProgress = vi.fn();

    const documents = await ingestDocuments({
      projectId: PROJECT_ID,
      files: [prd, notes],
      services,
      signal: signal(),
      onProgress,
    });

    expect(documents).toEqual(referencesFor([prd, notes]));
    expect(services.ingestion.ingest).toHaveBeenCalledWith(
      { projectId: PROJECT_ID, files: [prd, notes] },
      expect.any(AbortSignal),
      onProgress,
    );
  });

  it("refuses when the document services aren't available", async () => {
    await expect(
      ingestDocuments({ projectId: PROJECT_ID, files: [prd], services: null, signal: signal() }),
    ).rejects.toThrow(DOCUMENT_SERVICES_UNAVAILABLE_MESSAGE);
  });

  it("says ingestion failed, keeping the error code", async () => {
    const services = buildServices(() =>
      Promise.reject(new AppError("NETWORK_ERROR", "The server can't be reached.")),
    );

    const failure = ingestDocuments({
      projectId: PROJECT_ID,
      files: [prd],
      services,
      signal: signal(),
    });

    await expect(failure).rejects.toThrow(
      "Your documents couldn't be processed: The server can't be reached.",
    );
    await expect(failure).rejects.toMatchObject({ code: "NETWORK_ERROR" });
  });

  it("refuses when not every file came back processed", async () => {
    const services = buildServices(() => Promise.resolve(referencesFor([prd])));

    await expect(
      ingestDocuments({
        projectId: PROJECT_ID,
        files: [prd, notes],
        services,
        signal: signal(),
      }),
    ).rejects.toThrow(INCOMPLETE_INGESTION_MESSAGE);
  });

  it("passes a cancellation through unchanged", async () => {
    const controller = new AbortController();
    const cancellation = new DOMException("Cancelled", "AbortError");
    const services = buildServices(() => {
      controller.abort(cancellation);
      return Promise.reject(cancellation);
    });

    await expect(
      ingestDocuments({
        projectId: PROJECT_ID,
        files: [prd],
        services,
        signal: controller.signal,
      }),
    ).rejects.toBe(cancellation);
  });
});

describe("buildDocumentInstruction", () => {
  it("lists the indexed documents and their ids after the request, for rag_search", () => {
    expect(
      buildDocumentInstruction("Summarise the triage rules", [
        { id: "doc-1", fileName: "PRD.pdf" },
        { id: "doc-2", fileName: "notes.docx" },
      ]),
    ).toBe(
      [
        "Summarise the triage rules",
        "",
        "Attached documents:",
        "- PRD.pdf (document_id: doc-1)",
        "- notes.docx (document_id: doc-2)",
      ].join("\n"),
    );
  });

  it("leaves an instruction without documents unchanged", () => {
    expect(buildDocumentInstruction("Hello", [])).toBe("Hello");
  });
});
