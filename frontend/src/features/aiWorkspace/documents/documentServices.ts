import { readRagApiBaseUrl } from "../../tools";
import type { DocumentServices } from "./documentPipeline";
import { createRagDocumentIngestion } from "./ragDocumentIngestion";

/**
 * The document services the workspace uses, or null while they are unavailable. Registered once
 * at startup (`main.tsx`), like the API client's token provider, so the pipeline has no
 * knowledge of where the services live. Tests register their own or none.
 */
let registeredServices: DocumentServices | null = null;

export function registerDocumentServices(services: DocumentServices | null): void {
  registeredServices = services;
}

export function getDocumentServices(): DocumentServices | null {
  return registeredServices;
}

/**
 * The app's services: ingestion into the RAG API, or none when no RAG API is configured. The
 * browser never queries the documents; agents do, with their `rag_search` tool.
 */
export function registerDefaultDocumentServices(ragApiBaseUrl = readRagApiBaseUrl()): void {
  registerDocumentServices(
    ragApiBaseUrl ? { ingestion: createRagDocumentIngestion({ ragApiBaseUrl }) } : null,
  );
}
