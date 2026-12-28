/** One ingested version of a document, as the RAG API lists it. */
export interface DocumentVersion {
  versionNo: number;
  /** The RAG API doesn't document its status values; shown as it names them. */
  status: string;
  contentSha256: string;
  createdAt: string;
  ingestedAt: string | null;
}

/** A document of the active project's knowledge base. */
export interface ProjectDocument {
  id: string;
  name: string;
  /** The identifier the document was ingested under (e.g. its file name); empty when none. */
  sourceKey: string;
  createdAt: string;
  currentVersionNo: number | null;
  /** The status of the current version; empty when the document has no versions yet. */
  status: string;
  versions: DocumentVersion[];
}
