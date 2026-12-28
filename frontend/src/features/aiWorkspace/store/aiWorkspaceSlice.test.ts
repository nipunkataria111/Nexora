import { describe, expect, it } from "vitest";
import type { DocumentProgress } from "../documents/documentPipeline";
import { MOCK_WORKFLOWS } from "../mock/mockWorkflows";
import type { ApprovalRequest, RunEvent } from "../types";
import {
  aiWorkspaceReducer,
  approvalDecisionSubmitted,
  assistantReplied,
  conversationReset,
  createExecutionRun,
  documentProgressUpdated,
  documentsAdded,
  documentsProcessed,
  pendingDefinitionFailed,
  pendingDefinitionLoaded,
  requestSubmitted,
  runOpened,
  runPending,
  runProgressed,
  runTracked,
  runEventReceived,
  runResumed,
  runRetried,
  runStarted,
  runActivityReceived,
  runActivityStarted,
} from "./aiWorkspaceSlice";
import { parseActivityEvent } from "../liveActivity/runActivity";

const analyzePrd = MOCK_WORKFLOWS[0];
const approvalStepIndex = analyzePrd.steps.findIndex((step) => step.approval);
const approvalStep = analyzePrd.steps[approvalStepIndex];
const [firstStep, secondStep, thirdStep] = analyzePrd.steps;
const approvalRequest: ApprovalRequest = { ...approvalStep.approval!, revision: 0 };

type State = ReturnType<typeof startedState>;

function startedState(sourceDocuments: string[] = []) {
  const run = createExecutionRun("run-1", "Analyze the PRD", analyzePrd, sourceDocuments);
  let state = aiWorkspaceReducer(
    undefined,
    requestSubmitted({ text: "Analyze the PRD", attachments: [] }),
  );
  state = aiWorkspaceReducer(state, runStarted({ run, rationale: "Matched." }));
  return state;
}

function receive(state: State, ...events: RunEvent[]) {
  return events.reduce(
    (current, event) => aiWorkspaceReducer(current, runEventReceived(event)),
    state,
  );
}

const activeRun = (state: State) => state.runsById[state.activeRunId ?? ""];

const requestApproval = (request: ApprovalRequest = approvalRequest): RunEvent => ({
  type: "approval_requested",
  runId: "run-1",
  stepId: approvalStep.id,
  request,
});

/** One document's progress, with the service's stages as [name, state] pairs. */
function progress(
  fileName: string,
  phase: DocumentProgress["phase"],
  stages: Array<[string, DocumentProgress["stages"][number]["state"]]> = [],
): DocumentProgress {
  return {
    fileName,
    sizeBytes: null,
    phase,
    stages: stages.map(([name, state]) => ({ name, state })),
  };
}

describe("aiWorkspaceSlice", () => {
  it("ends the request in flight with the workflow's reply, keeping a retry for failures", () => {
    const payload = { text: "Go", attachments: [] };
    let state = aiWorkspaceReducer(undefined, requestSubmitted(payload));
    expect(state.isInterpreting).toBe(true);

    state = aiWorkspaceReducer(
      state,
      assistantReplied({ message: "Failed.", tone: "error", retryPayload: payload }),
    );

    expect(state.isInterpreting).toBe(false);
    expect(state.messages.at(-1)).toMatchObject({
      kind: "assistant",
      text: "Failed.",
      tone: "error",
      retryPayload: payload,
    });

    state = aiWorkspaceReducer(
      state,
      assistantReplied({ message: "Done.", tone: "default", retryPayload: null }),
    );
    expect(state.messages.at(-1)).toMatchObject({
      text: "Done.",
      tone: "default",
      retryPayload: null,
    });
  });

  it("keeps the run to resume and the files to download on the reply that reports them", () => {
    const run = { projectId: "p1", runId: "r1" };
    const files = [
      { id: "a1", key: "generated/deck.pptx", contentType: "", sizeBytes: 1, partial: false },
    ];

    const state = aiWorkspaceReducer(
      aiWorkspaceReducer(undefined, requestSubmitted({ text: "Go", attachments: [] })),
      assistantReplied({
        message: "Interrupted.",
        tone: "error",
        retryPayload: null,
        resume: run,
        generatedFiles: { run, files },
      }),
    );

    expect(state.messages.at(-1)).toMatchObject({ resume: run, generatedFiles: { run, files } });
  });

  it("marks the request as in flight again when a run is resumed, and takes back the offer to resume it", () => {
    const run = { projectId: "p1", runId: "r1" };
    const otherRun = { projectId: "p1", runId: "r2" };
    let state = aiWorkspaceReducer(undefined, requestSubmitted({ text: "Go", attachments: [] }));
    state = aiWorkspaceReducer(
      state,
      assistantReplied({ message: "One.", tone: "error", retryPayload: null, resume: run }),
    );
    state = aiWorkspaceReducer(
      state,
      assistantReplied({ message: "Two.", tone: "error", retryPayload: null, resume: otherRun }),
    );
    expect(state.isInterpreting).toBe(false);

    state = aiWorkspaceReducer(state, runResumed(run));

    expect(state.isInterpreting).toBe(true);
    const [, first, second] = state.messages;
    expect(first).toMatchObject({ text: "One.", resume: undefined });
    expect(second).toMatchObject({ text: "Two.", resume: otherRun });
  });

  it("starts every step pending and records the conversation", () => {
    const state = startedState();

    expect(activeRun(state).steps.every((step) => step.status === "pending")).toBe(true);
    expect(activeRun(state).steps.map((step) => step.stepId)).toEqual(
      analyzePrd.steps.map((step) => step.id),
    );
    expect(activeRun(state).steps.every((step) => step.reviews.length === 0)).toBe(true);
    expect(state.messages.map((message) => message.kind)).toEqual([
      "user",
      "assistant",
      "execution",
    ]);
    expect(state.isInterpreting).toBe(false);
  });

  it("remembers which files the run was started from", () => {
    expect(activeRun(startedState(["PRD_v2.pdf"])).sourceDocuments).toEqual(["PRD_v2.pdf"]);
  });

  it("keeps earlier runs when another request follows", () => {
    let state = startedState();
    state = aiWorkspaceReducer(
      state,
      requestSubmitted({ text: "Generate test cases", attachments: [] }),
    );
    const secondRun = createExecutionRun("run-2", "Generate test cases", MOCK_WORKFLOWS[4]);
    state = aiWorkspaceReducer(state, runStarted({ run: secondRun, rationale: "Matched." }));

    expect(Object.keys(state.runsById)).toEqual(["run-1", "run-2"]);
    expect(state.activeRunId).toBe("run-2");
  });

  it("ignores events from a run it does not know", () => {
    const state = receive(startedState(), {
      type: "step_started",
      runId: "an-older-run",
      stepId: firstStep.id,
    });

    expect(activeRun(state).steps[0].status).toBe("pending");
  });

  it("adds a result message pointing at the run once it completes", () => {
    const state = receive(startedState(), { type: "run_completed", runId: "run-1" });

    expect(activeRun(state).status).toBe("completed");
    expect(state.messages[state.messages.length - 1]).toMatchObject({
      kind: "result",
      runId: "run-1",
    });
  });

  it("marks the run failed and resets the failed step and those after it on retry", () => {
    let state = receive(
      startedState(),
      {
        type: "step_completed",
        runId: "run-1",
        stepId: firstStep.id,
        durationSeconds: 0.9,
        resultPreview: "Done.",
      },
      { type: "step_failed", runId: "run-1", stepId: secondStep.id, errorMessage: "No." },
    );
    expect(activeRun(state).status).toBe("failed");

    state = aiWorkspaceReducer(state, runRetried());

    expect(activeRun(state).status).toBe("running");
    expect(activeRun(state).attempt).toBe(2);
    expect(activeRun(state).steps[0].status).toBe("completed");
    expect(activeRun(state).steps[1]).toMatchObject({ status: "pending", errorMessage: null });
    expect(activeRun(state).steps[2].stepId).toBe(thirdStep.id);
  });

  describe("review history", () => {
    const pausedState = () => receive(startedState(), requestApproval());

    it("pauses the run on the step awaiting approval, with a pending first round", () => {
      const state = pausedState();

      expect(activeRun(state).status).toBe("awaiting_approval");
      expect(activeRun(state).steps[approvalStepIndex]).toMatchObject({
        status: "awaiting_approval",
        reviews: [{ request: approvalRequest, decision: null, comment: null }],
      });
    });

    it("records the decision on that round and resumes the step, without adding a message", () => {
      const messageCount = pausedState().messages.length;

      const state = aiWorkspaceReducer(
        pausedState(),
        approvalDecisionSubmitted({ decision: "request_changes", comment: "Be specific" }),
      );

      expect(activeRun(state).status).toBe("running");
      expect(activeRun(state).steps[approvalStepIndex]).toMatchObject({
        status: "running",
        reviews: [{ decision: "request_changes", comment: "Be specific" }],
      });
      expect(state.messages).toHaveLength(messageCount);
    });

    it("keeps every round, oldest first, when changes are requested and asked for again", () => {
      let state = aiWorkspaceReducer(
        pausedState(),
        approvalDecisionSubmitted({ decision: "request_changes", comment: "Add thresholds" }),
      );
      state = receive(state, requestApproval({ ...approvalRequest, revision: 1 }));
      state = aiWorkspaceReducer(
        state,
        approvalDecisionSubmitted({ decision: "approve", comment: null }),
      );

      expect(activeRun(state).steps[approvalStepIndex].reviews).toEqual([
        expect.objectContaining({
          request: expect.objectContaining({ revision: 0 }),
          decision: "request_changes",
          comment: "Add thresholds",
        }),
        expect.objectContaining({
          request: expect.objectContaining({ revision: 1 }),
          decision: "approve",
          comment: null,
        }),
      ]);
    });

    it("ignores a decision when nothing is awaiting approval", () => {
      const state = aiWorkspaceReducer(
        startedState(),
        approvalDecisionSubmitted({ decision: "approve", comment: null }),
      );

      expect(state).toEqual(startedState());
    });

    it("keeps the earlier rounds when a rejected step is retried and asked again", () => {
      let state = aiWorkspaceReducer(
        pausedState(),
        approvalDecisionSubmitted({ decision: "reject", comment: null }),
      );
      state = receive(state, {
        type: "step_failed",
        runId: "run-1",
        stepId: approvalStep.id,
        errorMessage: "Rejected.",
      });

      state = aiWorkspaceReducer(state, runRetried());
      expect(activeRun(state).steps[approvalStepIndex]).toMatchObject({
        status: "pending",
        reviews: [{ decision: "reject" }],
      });

      state = receive(state, requestApproval());
      expect(activeRun(state).steps[approvalStepIndex].reviews).toHaveLength(2);
    });
  });

  it("keeps each document's latest stage while documents are processed, then drops it", () => {
    const pdf = new File(["x"], "PRD.pdf");
    let state = aiWorkspaceReducer(
      undefined,
      requestSubmitted({
        text: "Go",
        attachments: [
          { id: "a1", name: pdf.name, sizeBytes: 1, mimeType: "application/pdf", previewUrl: null },
        ],
      }),
    );
    state = aiWorkspaceReducer(
      state,
      documentProgressUpdated(progress("PRD.pdf", "processing", [["extract", "active"]])),
    );
    state = aiWorkspaceReducer(state, documentProgressUpdated(progress("spec.docx", "queued")));
    state = aiWorkspaceReducer(
      state,
      documentProgressUpdated(progress("PRD.pdf", "processing", [["chunk", "active"]])),
    );

    expect(state.documentProgress).toEqual([
      progress("PRD.pdf", "processing", [["chunk", "active"]]),
      progress("spec.docx", "queued"),
    ]);

    state = aiWorkspaceReducer(state, documentsProcessed());
    expect(state.documentProgress).toEqual([]);
    expect(state.isProcessingDocuments).toBe(false);

    state = aiWorkspaceReducer(
      state,
      documentProgressUpdated(progress("PRD.pdf", "processing", [["late", "active"]])),
    );
    expect(state.documentProgress).toEqual([]);
  });

  it("collects the conversation's documents per project, newest last", () => {
    const prd = { id: "doc-1", fileName: "PRD.pdf" };
    const spec = { id: "doc-2", fileName: "spec.docx" };
    let state = aiWorkspaceReducer(
      undefined,
      documentsAdded({ projectId: "p1", documents: [prd] }),
    );
    state = aiWorkspaceReducer(state, documentsAdded({ projectId: "p1", documents: [spec, prd] }));
    expect(state.conversationDocuments).toEqual({ projectId: "p1", documents: [spec, prd] });

    state = aiWorkspaceReducer(state, documentsAdded({ projectId: "p2", documents: [spec] }));
    expect(state.conversationDocuments).toEqual({ projectId: "p2", documents: [spec] });

    expect(aiWorkspaceReducer(state, conversationReset()).conversationDocuments).toBeNull();
  });

  it("collects the followed run's activity, then keeps it with the reply", () => {
    const event = (runId: string, sequence: number) => {
      const parsed = parseActivityEvent(
        JSON.stringify({
          eventId: `${runId}:${sequence}`,
          eventType: "StepStarted",
          runId,
          sequence,
        }),
      );
      if (!parsed) throw new Error("not an event");
      return parsed;
    };
    let state = aiWorkspaceReducer(
      undefined,
      runActivityStarted({ projectId: "p1", runId: "run-1" }),
    );
    state = aiWorkspaceReducer(state, runActivityReceived(event("run-1", 2)));
    state = aiWorkspaceReducer(state, runActivityReceived(event("run-1", 1)));
    state = aiWorkspaceReducer(state, runActivityReceived(event("run-1", 1)));
    state = aiWorkspaceReducer(state, runActivityReceived(event("other-run", 1)));
    expect(state.liveActivity?.events.map((item) => item.id)).toEqual(["run-1:1", "run-1:2"]);

    // Following the same run again (after a person answered it) keeps what is shown; another run starts afresh.
    state = aiWorkspaceReducer(state, runActivityStarted({ projectId: "p1", runId: "RUN-1" }));
    expect(state.liveActivity?.events).toHaveLength(2);
    expect(
      aiWorkspaceReducer(state, runActivityStarted({ projectId: "p1", runId: "run-2" }))
        .liveActivity?.events,
    ).toEqual([]);

    const activity = state.liveActivity?.events;
    state = aiWorkspaceReducer(
      state,
      assistantReplied({ message: "Done", tone: "default", retryPayload: null, activity }),
    );

    expect(state.liveActivity).toBeNull();
    expect(state.messages.at(-1)).toMatchObject({ kind: "assistant", activity });
  });

  it("returns to the initial state on reset", () => {
    expect(aiWorkspaceReducer(startedState(), conversationReset())).toEqual({
      messages: [],
      isInterpreting: false,
      isRouting: false,
      lastWorkflow: null,
      isProcessingDocuments: false,
      documentProgress: [],
      conversationDocuments: null,
      liveActivity: null,
      runsById: {},
      activeRunId: null,
      trackedRunsById: {},
      activeTrackedRunId: null,
      pendingRun: null,
      answerInProgress: null,
      openedWorkflowId: null,
    });
  });

  describe("a request that is still starting", () => {
    const definition = {
      steps: [{ id: "step-1", label: "First", agentIds: ["agent-1"], outputVariable: "" }],
      agents: [{ id: "agent-1", name: "Agent One", description: "" }],
    };
    const snapshot = { id: "run-9", status: "Running", currentStep: null };

    function submittedState() {
      let state = aiWorkspaceReducer(undefined, requestSubmitted({ text: "Go", attachments: [] }));
      state = aiWorkspaceReducer(
        state,
        runPending({ workflowName: "Any workflow", sourceDocuments: ["a.pdf"], startedAtMs: 1 }),
      );
      return state;
    }

    function track(state: ReturnType<typeof submittedState>) {
      return aiWorkspaceReducer(
        state,
        runTracked({
          snapshot,
          projectId: "project-1",
          workflowName: "Any workflow",
          sourceDocuments: ["a.pdf"],
          startedAtMs: 2,
        }),
      );
    }

    it("holds the workflow's steps once they are read, and carries them to the run", () => {
      let state = submittedState();
      expect(state.pendingRun).toMatchObject({ definitionStatus: "loading", definition: null });

      state = aiWorkspaceReducer(state, pendingDefinitionLoaded(definition));
      expect(state.pendingRun).toMatchObject({ definitionStatus: "loaded", definition });

      state = track(state);
      expect(state.pendingRun).toBeNull();
      expect(state.trackedRunsById["run-9"]).toMatchObject({
        definitionStatus: "loaded",
        definition,
      });
    });

    it("keeps the run waiting for its steps when they were not read before it started", () => {
      const state = track(submittedState());

      expect(state.trackedRunsById["run-9"]).toMatchObject({
        definitionStatus: "loading",
        definition: null,
      });
    });

    it("remembers that the steps could not be read", () => {
      const state = aiWorkspaceReducer(submittedState(), pendingDefinitionFailed());

      expect(state.pendingRun?.definitionStatus).toBe("failed");
    });

    it("is dropped when the request ends without a run", () => {
      const state = aiWorkspaceReducer(
        submittedState(),
        assistantReplied({ message: "Refused.", tone: "error", retryPayload: null }),
      );

      expect(state.pendingRun).toBeNull();
    });
  });
});

describe("opening a run from outside the chat", () => {
  const opened = {
    snapshot: { id: "run-history", status: "Running", currentStep: "review" },
    projectId: "project-1",
    workflowId: "workflow-1",
    workflowName: "PRD to Backlog",
    request: "Write the stories.",
    sourceDocuments: [],
    startedAtMs: 1,
  };

  it("adds the request and the run to the conversation, and remembers its workflow", () => {
    const state = aiWorkspaceReducer(undefined, runOpened(opened));

    expect(state.messages.map((message) => message.kind)).toEqual(["user", "run_activity"]);
    expect(state.activeTrackedRunId).toBe("run-history");
    expect(state.openedWorkflowId).toBe("workflow-1");
  });

  it("does not list a run twice, and keeps what is already known of it", () => {
    const first = aiWorkspaceReducer(undefined, runOpened(opened));
    const progressed = aiWorkspaceReducer(
      first,
      runProgressed({
        runId: "run-history",
        snapshot: { ...opened.snapshot, status: "Failed" },
        journal: [{ sequence: 1, type: "StepStarted", data: { stepId: "review" } }],
      }),
    );

    const reopened = aiWorkspaceReducer(progressed, runOpened(opened));

    expect(reopened.messages).toHaveLength(2);
    expect(reopened.trackedRunsById["run-history"].journal).toHaveLength(1);
    expect(reopened.trackedRunsById["run-history"].snapshot?.status).toBe("Running");
  });

  it("forgets the opened workflow when a new chat starts", () => {
    const state = aiWorkspaceReducer(
      aiWorkspaceReducer(undefined, runOpened(opened)),
      conversationReset(),
    );

    expect(state.openedWorkflowId).toBeNull();
  });
});
