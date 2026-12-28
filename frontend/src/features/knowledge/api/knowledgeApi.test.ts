import { describe, expect, it } from "vitest";
import { normalizeKnowledgeDocument, normalizeKnowledgePage } from "./knowledgeApi";

const RECORD = {
  id: "d1",
  projectId: "p1",
  projectName: "Project",
  workflowId: "w1",
  workflowName: "Workflow",
  workflowRunId: "r1",
  title: "Title",
  preview: "Preview",
  documentType: "markdown",
  approvedAt: "2026-12-14T10:00:00Z",
};

describe("knowledge API normalisation", () => {
  it("reads a document and keeps the run it came from", () => {
    expect(normalizeKnowledgeDocument({ ...RECORD, content: "# Full" })).toMatchObject({
      id: "d1",
      workflowRunId: "r1",
      content: "# Full",
      documentType: "markdown",
    });
    expect(normalizeKnowledgeDocument(RECORD).content).toBeNull();
  });

  it("falls back to Markdown for an unknown type and rejects a record without ids", () => {
    expect(normalizeKnowledgeDocument({ ...RECORD, documentType: "exotic" }).documentType).toBe(
      "markdown",
    );
    expect(() => normalizeKnowledgeDocument({ ...RECORD, workflowRunId: "" })).toThrow();
    expect(() => normalizeKnowledgeDocument(null)).toThrow();
  });

  it("reads a page and its cursor", () => {
    expect(normalizeKnowledgePage({ items: [RECORD], page: { nextCursor: "c2" } })).toMatchObject({
      documents: [{ id: "d1" }],
      nextCursor: "c2",
    });
    expect(normalizeKnowledgePage({ items: [], page: { nextCursor: null } }).nextCursor).toBeNull();
  });
});
