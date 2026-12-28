import { describe, expect, it } from "vitest";
import {
  DOCUMENTS_UNAVAILABLE_MESSAGE,
  getSubmitBlocker,
  NO_PROJECT_MESSAGE,
  NO_WORKFLOW_MESSAGE,
} from "./submitValidation";

describe("getSubmitBlocker", () => {
  const ready = {
    projectId: "p1",
    workflowId: "w1",
    attachmentCount: 0,
    documentsAvailable: false,
  };

  it("lets a prompt with a project and a workflow through", () => {
    expect(getSubmitBlocker(ready)).toBeNull();
  });

  it("needs a project", () => {
    expect(getSubmitBlocker({ ...ready, projectId: null })).toBe(NO_PROJECT_MESSAGE);
  });

  it("needs a workflow", () => {
    expect(getSubmitBlocker({ ...ready, workflowId: null })).toBe(NO_WORKFLOW_MESSAGE);
  });

  it("refuses documents while the document services are unavailable", () => {
    expect(getSubmitBlocker({ ...ready, attachmentCount: 1 })).toBe(DOCUMENTS_UNAVAILABLE_MESSAGE);
  });

  it("lets documents through once the document services are available", () => {
    expect(getSubmitBlocker({ ...ready, attachmentCount: 2, documentsAvailable: true })).toBeNull();
  });

  it("reports the project before the workflow, and the workflow before the documents", () => {
    expect(
      getSubmitBlocker({ ...ready, projectId: null, workflowId: null, attachmentCount: 2 }),
    ).toBe(NO_PROJECT_MESSAGE);
    expect(getSubmitBlocker({ ...ready, workflowId: null, attachmentCount: 2 })).toBe(
      NO_WORKFLOW_MESSAGE,
    );
  });
});
