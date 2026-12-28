export type KnowledgeDocumentType = "markdown" | "text" | "json";

/** An approved document as the Knowledge list shows it. `content` is only present on a single document. */
export interface KnowledgeDocument {
  id: string;
  projectId: string;
  projectName: string;
  workflowId: string;
  workflowName: string;
  /** The exact execution the document came from. */
  workflowRunId: string;
  title: string;
  preview: string;
  content: string | null;
  documentType: KnowledgeDocumentType;
  approvedAt: string;
}

export interface KnowledgePage {
  documents: KnowledgeDocument[];
  nextCursor: string | null;
}

export interface KnowledgeQuery {
  projectId: string;
  workflowId?: string;
  search?: string;
  cursor?: string | null;
  limit?: number;
}
