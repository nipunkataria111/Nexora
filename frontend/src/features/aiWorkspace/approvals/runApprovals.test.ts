import { describe, expect, it } from "vitest";
import type { JournalEntry } from "../types";
import { formatToolArguments, readRunApprovals } from "./runApprovals";

function requested(sequence: number, approvalId: string, toolName = "rag_search"): JournalEntry {
  return {
    sequence,
    type: "ApprovalRequested",
    data: {
      approvalId,
      agentId: "agent-1",
      toolName,
      arguments: '{"query":"refunds"}',
      status: "Pending",
    },
  };
}

function decided(sequence: number, approvalId: string): JournalEntry {
  return { sequence, type: "ApprovalDecided", data: { approvalId, status: "Approved" } };
}

describe("readRunApprovals", () => {
  it("offers a request until the journal records its decision", () => {
    expect(readRunApprovals([requested(1, "a-1")])).toEqual({
      pending: [
        {
          approvalId: "a-1",
          agentId: "agent-1",
          stepId: "",
          toolName: "rag_search",
          arguments: '{\n  "query": "refunds"\n}',
        },
      ],
      hasDecided: false,
    });
    expect(readRunApprovals([requested(1, "a-1"), decided(2, "a-1")])).toEqual({
      pending: [],
      hasDecided: true,
    });
  });

  it("marks a request only the run's starter may approve", () => {
    const restricted = requested(1, "a-1");
    restricted.data.starterOnly = "true";
    expect(readRunApprovals([restricted]).pending[0].isStarterOnly).toBe(true);
    expect(readRunApprovals([requested(1, "a-2")]).pending[0].isStarterOnly).toBeUndefined();
  });

  it("treats a decision this browser sent as made before the journal records it", () => {
    expect(readRunApprovals([requested(1, "a-1")], ["a-1"])).toEqual({
      pending: [],
      hasDecided: true,
    });
  });

  it("counts a request the backend approved itself (ApprovalAutoApproved) as decided", () => {
    const autoApproved: JournalEntry = {
      sequence: 2,
      type: "ApprovalAutoApproved",
      data: { approvalId: "a-1", status: "Approved" },
    };
    expect(readRunApprovals([requested(1, "a-1"), autoApproved]).pending).toEqual([]);
  });

  it("still offers a request the backend waits on after every tool call was approved", () => {
    const journal = [requested(1, "a-1"), requested(2, "a-2"), requested(3, "a-3", "delete_all")];
    const state = readRunApprovals(journal, ["a-1", "a-2"]);
    expect(state.pending.map((request) => request.approvalId)).toEqual(["a-3"]);
    expect(state.hasDecided).toBe(true);
  });

  it("keeps every open request, oldest first (parallel agents may each ask)", () => {
    const journal = [
      requested(1, "a-1"),
      decided(2, "a-1"),
      requested(3, "a-2", "jira"),
      requested(4, "a-3"),
    ];
    expect(readRunApprovals(journal).pending.map((request) => request.approvalId)).toEqual([
      "a-2",
      "a-3",
    ]);
  });
});

describe("formatToolArguments", () => {
  it("indents JSON, also JSON sent as a JSON string, and keeps anything else as it came", () => {
    expect(formatToolArguments('{"a":1}')).toBe('{\n  "a": 1\n}');
    expect(formatToolArguments(JSON.stringify('{"a":1}'))).toBe('{\n  "a": 1\n}');
    expect(formatToolArguments("query=refunds")).toBe("query=refunds");
    expect(formatToolArguments(undefined)).toBe("");
  });
});

describe("approvals of an attempt that ended", () => {
  it("offers only the new request after the run is resumed", () => {
    const journal: JournalEntry[] = [
      requested(1, "before"),
      { sequence: 2, type: "RunFailed", data: {} },
      { sequence: 3, type: "RunResumed", data: {} },
      requested(4, "after"),
    ];

    expect(readRunApprovals(journal).pending.map((approval) => approval.approvalId)).toEqual([
      "after",
    ]);
  });
});
