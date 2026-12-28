import { describe, expect, it } from "vitest";
import type { JournalEntry } from "../types";
import { readInputOptions, readRunInputRequests, readSelectionRule } from "./runInputRequests";

function requested(sequence: number, inputId: string, context = ""): JournalEntry {
  return {
    sequence,
    type: "HumanInputRequested",
    data: { inputId, agentId: "agent-1", question: " Which region? ", context },
  };
}

function provided(sequence: number, inputId: string): JournalEntry {
  return { sequence, type: "HumanInputProvided", data: { inputId } };
}

describe("readRunInputRequests", () => {
  it("asks a question until the journal records its answer", () => {
    expect(readRunInputRequests([requested(1, "i-1", "Not in the brief.")])).toEqual({
      pending: [
        {
          inputId: "i-1",
          agentId: "agent-1",
          stepId: "",
          question: "Which region?",
          context: "Not in the brief.",
          options: [],
          allowsMultiple: false,
          maxSelections: null,
          allowsText: true,
        },
      ],
      hasAnswered: false,
    });
    expect(readRunInputRequests([requested(1, "i-1"), provided(2, "i-1")])).toEqual({
      pending: [],
      hasAnswered: true,
    });
  });

  it("treats an answer this browser sent as given before the journal records it", () => {
    expect(readRunInputRequests([requested(1, "i-1")], ["i-1"]).pending).toEqual([]);
  });

  it("reads the options a question suggests", () => {
    const journal: JournalEntry[] = [
      {
        sequence: 1,
        type: "HumanInputRequested",
        data: { inputId: "i-1", question: "Which region?", options: '["North"," South ","North"]' },
      },
    ];
    expect(readRunInputRequests(journal).pending[0].options).toEqual(["North", "South"]);
  });

  it("allows only the options when the question says it takes no other text", () => {
    const journal: JournalEntry[] = [
      {
        sequence: 1,
        type: "HumanInputRequested",
        data: { inputId: "i-1", question: "Which?", options: '["A","B"]', allowText: "false" },
      },
    ];
    expect(readRunInputRequests(journal).pending[0].allowsText).toBe(false);
  });

  it("reads options as a JSON list of text or labelled objects, or one per line", () => {
    expect(readInputOptions(undefined)).toEqual([]);
    expect(readInputOptions("[]")).toEqual([]);
    expect(readInputOptions('[{"label":"Yes"},{"value":"No"},""]')).toEqual(["Yes", "No"]);
    expect(readInputOptions("Yes\nNo\n")).toEqual(["Yes", "No"]);
  });

  it("follows the backend's allowMultiple and maxSelections", () => {
    expect(readSelectionRule({ allowMultiple: "true", maxSelections: "2" }, "Which?")).toEqual({
      allowsMultiple: true,
      maxSelections: 2,
    });
    // The flag wins over the question's wording.
    expect(
      readSelectionRule({ allowMultiple: "false", maxSelections: "1" }, "Pick up to 2"),
    ).toEqual({ allowsMultiple: false, maxSelections: null });
    expect(readSelectionRule({ allowMultiple: "true" }, "Which?")).toEqual({
      allowsMultiple: true,
      maxSelections: null,
    });
  });

  it("falls back to the question when the event has no allowMultiple", () => {
    expect(readSelectionRule({}, "Which direction? (choose up to 2)")).toEqual({
      allowsMultiple: true,
      maxSelections: 2,
    });
    expect(readSelectionRule({}, "Which markets? Select all that apply.")).toEqual({
      allowsMultiple: true,
      maxSelections: null,
    });
    expect(readSelectionRule({}, "Which region?")).toEqual({
      allowsMultiple: false,
      maxSelections: null,
    });
  });

  it("keeps every open question, oldest first, and ignores other events", () => {
    const journal: JournalEntry[] = [
      requested(1, "i-1"),
      { sequence: 2, type: "ApprovalRequested", data: { approvalId: "a-1" } },
      requested(3, "i-2"),
    ];
    expect(readRunInputRequests(journal).pending.map((request) => request.inputId)).toEqual([
      "i-1",
      "i-2",
    ]);
  });
});

function event(sequence: number, type: string, stepId = ""): JournalEntry {
  return { sequence, type, data: stepId ? { stepId } : {} };
}

function requestedAtStep(sequence: number, inputId: string, stepId: string): JournalEntry {
  return { sequence, type: "HumanInputRequested", data: { inputId, stepId, question: "Who?" } };
}

function listOpenIds(journal: readonly JournalEntry[]): string[] {
  return readRunInputRequests(journal).pending.map((request) => request.inputId);
}

describe("questions of an attempt that ended", () => {
  it("asks only the new question after a run that timed out waiting is resumed", () => {
    // As the backend journals it: the unanswered question is never answered or withdrawn.
    expect(
      listOpenIds([
        requestedAtStep(1, "before", "summarize"),
        event(2, "StepFailed", "summarize"),
        event(3, "RunFailed"),
        event(4, "RunResumed"),
        event(5, "RunStarted"),
        event(6, "StepStarted", "summarize"),
        requestedAtStep(7, "after", "summarize"),
      ]),
    ).toEqual(["after"]);
  });

  it.each(["RunFailed", "RunCancelled", "RunInterrupted", "RunResumed"])(
    "stops asking once the journal records %s",
    (type) => {
      expect(listOpenIds([requestedAtStep(1, "i-1", "summarize"), event(2, type)])).toEqual([]);
    },
  );

  it("keeps the questions of other steps when one step fails", () => {
    expect(
      listOpenIds([
        requestedAtStep(1, "i-1", "research"),
        requestedAtStep(2, "i-2", "summarize"),
        event(3, "StepFailed", "research"),
      ]),
    ).toEqual(["i-2"]);
  });

  it("keeps a question open while its run carries on", () => {
    expect(
      listOpenIds([
        event(1, "RunStarted"),
        requestedAtStep(2, "i-1", "summarize"),
        event(3, "StepStarted", "research"),
        event(4, "StepCompleted", "research"),
        event(5, "ToolFailed", "summarize"),
      ]),
    ).toEqual(["i-1"]);
  });
});
