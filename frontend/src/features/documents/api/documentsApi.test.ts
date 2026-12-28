import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { MOCK_RAG_API_KEY } from "../../../test/mocks/ragHandlers";
import { server } from "../../../test/server";
import { UNNAMED_DOCUMENT_LABEL } from "../documentsLabels";
import {
  DOCUMENT_PAGE_SIZE,
  fetchProjectDocuments,
  normalizeDocument,
  normalizeDocumentPage,
} from "./documentsApi";

const RAG_BASE_URL = "https://rag.example.com";

function documentRecord(documentId: string, overrides: Record<string, unknown> = {}) {
  return {
    document_id: documentId,
    created_at: "2026-10-13T09:42:00Z",
    current_version_no: 2,
    versions: [
      { version_no: 1, status: "ready", content_sha256: "a", created_at: "2026-10-13T09:42:00Z" },
      {
        version_no: 2,
        status: "processing",
        content_sha256: "b",
        created_at: "2026-10-14T09:42:00Z",
      },
    ],
    ...overrides,
  };
}

describe("normalizeDocument", () => {
  it("takes the status from the current version and lists versions newest first", () => {
    const document = normalizeDocument(documentRecord("doc-1", { display_name: "PRD.pdf" }));

    expect(document).toMatchObject({ id: "doc-1", name: "PRD.pdf", status: "processing" });
    expect(document?.currentVersionNo).toBe(2);
    expect(document?.versions.map((version) => version.versionNo)).toEqual([2, 1]);
  });

  it("names a document by its source key, then a generic label", () => {
    expect(normalizeDocument(documentRecord("doc-1", { source_key: "spec.docx" }))?.name).toBe(
      "spec.docx",
    );
    expect(normalizeDocument(documentRecord("doc-1"))?.name).toBe(UNNAMED_DOCUMENT_LABEL);
  });

  it("drops deleted, id-less and malformed records", () => {
    expect(
      normalizeDocument(documentRecord("doc-1", { deleted_at: "2026-10-15T00:00:00Z" })),
    ).toBeNull();
    expect(normalizeDocument({ created_at: "2026-10-13T09:42:00Z" })).toBeNull();
    expect(normalizeDocument("nonsense")).toBeNull();
    expect(
      normalizeDocumentPage({ items: [null, documentRecord("doc-1")] }).documents,
    ).toHaveLength(1);
  });
});

describe("fetchProjectDocuments", () => {
  it("follows the cursor until every page is read, sending the key and the project", async () => {
    const requests: URL[] = [];
    server.use(
      http.get(`${RAG_BASE_URL}/v1/documents`, ({ request }) => {
        const url = new URL(request.url);
        requests.push(url);
        expect(request.headers.get("Authorization")).toBe(`Bearer ${MOCK_RAG_API_KEY}`);
        return url.searchParams.get("cursor")
          ? HttpResponse.json({ items: [documentRecord("doc-2")], next_cursor: null })
          : HttpResponse.json({ items: [documentRecord("doc-1")], next_cursor: "page-2" });
      }),
    );

    const documents = await fetchProjectDocuments(
      "project-1",
      new AbortController().signal,
      RAG_BASE_URL,
    );

    expect(documents.map((document) => document.id)).toEqual(["doc-1", "doc-2"]);
    expect(requests.map((url) => url.searchParams.get("project_id"))).toEqual([
      "project-1",
      "project-1",
    ]);
    expect(requests[0].searchParams.get("limit")).toBe(String(DOCUMENT_PAGE_SIZE));
    expect(requests[1].searchParams.get("cursor")).toBe("page-2");
  });

  it("fails clearly when no RAG API is configured", async () => {
    await expect(
      fetchProjectDocuments("project-1", new AbortController().signal, ""),
    ).rejects.toMatchObject({ message: expect.stringContaining("document service") });
  });
});
