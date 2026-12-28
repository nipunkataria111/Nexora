import { afterEach, describe, expect, it } from "vitest";
import type { DocumentServices } from "./documentPipeline";
import {
  getDocumentServices,
  registerDefaultDocumentServices,
  registerDocumentServices,
} from "./documentServices";

afterEach(() => registerDocumentServices(null));

describe("document services registry", () => {
  it("has no services until some are registered", () => {
    expect(getDocumentServices()).toBeNull();
  });

  it("serves the services that were registered, and none after they are cleared", () => {
    const services: DocumentServices = {
      ingestion: { ingest: () => Promise.resolve([]) },
    };

    registerDocumentServices(services);
    expect(getDocumentServices()).toBe(services);

    registerDocumentServices(null);
    expect(getDocumentServices()).toBeNull();
  });

  it("registers ingestion into the RAG API at startup", () => {
    registerDefaultDocumentServices("https://rag.example.com");
    expect(getDocumentServices()?.ingestion.ingest).toEqual(expect.any(Function));
    expect(getDocumentServices()).toEqual({ ingestion: expect.any(Object) });
  });

  it("registers none when no RAG API is configured, so attachments are refused", () => {
    registerDefaultDocumentServices("");
    expect(getDocumentServices()).toBeNull();
  });
});
