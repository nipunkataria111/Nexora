import { describe, expect, it } from "vitest";
import {
  describeDocumentActivity,
  listDocumentSteps,
  measureDocumentProgress,
  toStageLabel,
} from "./describeDocumentProgress";
import type { DocumentProgress } from "./documentPipeline";

function progress(
  phase: DocumentProgress["phase"],
  stages: DocumentProgress["stages"] = [],
): DocumentProgress {
  return { fileName: "PRD.pdf", sizeBytes: 2048, phase, stages };
}

describe("document progress", () => {
  it("humanises the service's stage names", () => {
    expect(toStageLabel("extract_text")).toBe("Extract text");
    expect(toStageLabel("")).toBe("");
  });

  it("lists upload, the service's stages and ready, each with its state", () => {
    const processing = progress("processing", [
      { name: "extract", state: "done" },
      { name: "chunk", state: "active" },
      { name: "embed", state: "waiting" },
    ]);

    expect(listDocumentSteps(processing)).toEqual([
      { label: "Upload", state: "done" },
      { label: "Extract", state: "done" },
      { label: "Chunk", state: "active" },
      { label: "Embed", state: "waiting" },
      { label: "Ready", state: "waiting" },
    ]);
    expect(measureDocumentProgress(processing)).toBe(40);
    expect(describeDocumentActivity(processing)).toBe("Chunk…");
  });

  it("shows one processing step until the service names its stages", () => {
    expect(listDocumentSteps(progress("uploading")).map((step) => step.state)).toEqual([
      "active",
      "waiting",
      "waiting",
    ]);
    expect(describeDocumentActivity(progress("queued"))).toBe("Waiting to be processed");
    expect(measureDocumentProgress(progress("queued"))).toBe(33);
    expect(measureDocumentProgress(progress("ready"))).toBe(100);
    expect(describeDocumentActivity(progress("ready"))).toBe("Ready for the agents to search");
  });
});
