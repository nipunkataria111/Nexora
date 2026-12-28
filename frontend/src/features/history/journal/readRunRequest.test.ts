import { describe, expect, it } from "vitest";
import type { JournalEvent, JournalStep } from "../types";
import { findRunRequest, splitInstruction } from "./readRunRequest";

const INSTRUCTION = [
  "Analyse the T-shirt market",
  "for India.",
  "",
  "Attached documents:",
  "- Market.pdf (document_id: doc-1)",
  "- Costs (2026).docx (document_id: doc-2)",
].join("\n");

function runEvent(type: string, data: Record<string, string>): JournalEvent {
  return { sequence: 1, type, timestamp: null, data };
}

function firstStep(overrides: Partial<JournalStep>): JournalStep {
  return { input: [], output: [], agentInput: [], ...overrides } as JournalStep;
}

describe("splitInstruction", () => {
  it("separates the attached documents from the prompt", () => {
    expect(splitInstruction(INSTRUCTION)).toEqual({
      prompt: "Analyse the T-shirt market\nfor India.",
      documents: [
        { name: "Market.pdf", documentId: "doc-1" },
        { name: "Costs (2026).docx", documentId: "doc-2" },
      ],
    });
  });

  it("keeps a prompt without a documents list whole", () => {
    expect(splitInstruction("  Just a question  ")).toEqual({
      prompt: "Just a question",
      documents: [],
    });
    // A heading with no document lines is part of the prompt, not a list.
    expect(splitInstruction("See below\nAttached documents:\nnone").documents).toEqual([]);
  });
});

describe("findRunRequest", () => {
  it("reads the instruction from a run-level event first", () => {
    const request = findRunRequest(
      [runEvent("RunSubmitted", { workflowId: "w", Instruction: INSTRUCTION })],
      firstStep({ agentInput: ["something else"] }),
    );
    expect(request?.prompt).toBe("Analyse the T-shirt market\nfor India.");
    expect(request?.documents).toHaveLength(2);
  });

  it("falls back to an instruction variable, then to what the first agent was sent", () => {
    expect(
      findRunRequest(
        [],
        firstStep({ output: [{ key: "instruction", label: "", value: "Hi", producedBy: null }] }),
      )?.prompt,
    ).toBe("Hi");
    expect(findRunRequest([], firstStep({ agentInput: [INSTRUCTION] }))?.documents).toHaveLength(2);
  });

  it("is null when nothing records the request", () => {
    expect(findRunRequest([runEvent("RunStarted", {})], null)).toBeNull();
    expect(findRunRequest([], firstStep({}))).toBeNull();
  });
});
