import { afterEach, describe, expect, it, vi } from "vitest";
import { AppError } from "../../../errors";
import { createAppStore } from "../../../store/store";
import { answerRunInput, fetchRun, fetchRunJournal } from "../api/runsApi";
import { deriveRunView } from "../runView/deriveRunView";
import { followWorkflowRun } from "../services/workflowRunExecutor";
import type { QuestionAnswer } from "../humanInput/runInputRequests";
import { runProgressed, runTracked, selectActiveTrackedRun } from "./aiWorkspaceSlice";
import { submitRunInput, submitRunInputs } from "./aiWorkspaceThunks";

vi.mock("../api/runsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/runsApi")>()),
  answerRunInput: vi.fn(),
  fetchRun: vi.fn(),
  fetchRunJournal: vi.fn(),
}));
vi.mock("../services/workflowRunExecutor", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../services/workflowRunExecutor")>()),
  followWorkflowRun: vi.fn(),
}));

const PROJECT_ID = "project-1";
const RUN_ID = "run-1";

/** A run waiting on as many questions as asked for. */
function storeWithQuestions(count: number) {
  const store = createAppStore();
  const snapshot = { id: RUN_ID, status: "AwaitingInput", currentStep: "analyst" };
  store.dispatch(
    runTracked({
      snapshot,
      projectId: PROJECT_ID,
      workflowName: "Workflow",
      sourceDocuments: [],
      startedAtMs: 0,
    }),
  );
  store.dispatch(
    runProgressed({
      runId: RUN_ID,
      snapshot,
      journal: Array.from({ length: count }, (_, position) => ({
        sequence: position + 1,
        type: "HumanInputRequested",
        data: { inputId: `i-${position + 1}`, question: `Question ${position + 1}?` },
      })),
    }),
  );
  return store;
}

function answersFor(count: number): QuestionAnswer[] {
  return Array.from({ length: count }, (_, position) => ({
    inputId: `i-${position + 1}`,
    answer: { selectedOptions: [], response: `answer ${position + 1}` },
  }));
}

function openQuestions(store: ReturnType<typeof createAppStore>): string[] {
  const tracked = selectActiveTrackedRun(store.getState());
  return tracked ? deriveRunView(tracked).inputs.pending.map((request) => request.inputId) : [];
}

const sentIds = () => vi.mocked(answerRunInput).mock.calls.map((call) => call[2]);

describe("submitRunInputs", () => {
  afterEach(() => vi.resetAllMocks());

  it.each([1, 3, 25])("sends all %i answers in order, then follows the run once", async (count) => {
    vi.mocked(followWorkflowRun).mockRejectedValue(new Error("not followed in this test"));
    const store = storeWithQuestions(count);

    await store.dispatch(submitRunInputs(answersFor(count)));

    expect(sentIds()).toEqual(answersFor(count).map((answer) => answer.inputId));
    expect(openQuestions(store)).toEqual([]);
    expect(followWorkflowRun).toHaveBeenCalledTimes(1);
    expect(store.getState().aiWorkspace.answerInProgress).toBeNull();
  });

  it("keeps the unsent questions open when one isn't accepted, and a retry sends only those", async () => {
    vi.mocked(answerRunInput)
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new AppError("NETWORK_ERROR", "The network is down."));
    const store = storeWithQuestions(3);

    await expect(store.dispatch(submitRunInputs(answersFor(3)))).rejects.toThrow(
      "1 of 3 answers were sent. The network is down.",
    );

    expect(sentIds()).toEqual(["i-1", "i-2"]);
    expect(openQuestions(store)).toEqual(["i-2", "i-3"]);
    expect(followWorkflowRun).not.toHaveBeenCalled();
    expect(store.getState().aiWorkspace.answerInProgress).toBeNull();

    vi.mocked(answerRunInput).mockReset();
    vi.mocked(followWorkflowRun).mockRejectedValue(new Error("not followed in this test"));
    await store.dispatch(submitRunInputs(answersFor(3).slice(1)));

    expect(sentIds()).toEqual(["i-2", "i-3"]);
    expect(openQuestions(store)).toEqual([]);
  });

  it("carries on past a question that was closed meanwhile", async () => {
    vi.mocked(answerRunInput)
      .mockRejectedValueOnce(new AppError("NOT_FOUND", "not pending"))
      .mockResolvedValue(undefined);
    // Reading the run again shows the first question was answered elsewhere.
    vi.mocked(fetchRun).mockResolvedValue({
      id: RUN_ID,
      status: "AwaitingInput",
      currentStep: "analyst",
    });
    vi.mocked(fetchRunJournal).mockResolvedValue([
      { sequence: 100, type: "HumanInputProvided", data: { inputId: "i-1" } },
    ]);
    vi.mocked(followWorkflowRun).mockRejectedValue(new Error("not followed in this test"));
    const store = storeWithQuestions(2);

    await store.dispatch(submitRunInputs(answersFor(2)));

    expect(sentIds()).toEqual(["i-1", "i-2"]);
    expect(openQuestions(store)).toEqual([]);
  });

  it("answers the oldest open question with a reply that names none", async () => {
    vi.mocked(followWorkflowRun).mockRejectedValue(new Error("not followed in this test"));
    const store = storeWithQuestions(2);

    await store.dispatch(submitRunInput({ selectedOptions: [], response: "a reply" }));

    expect(sentIds()).toEqual(["i-1"]);
    expect(openQuestions(store)).toEqual(["i-2"]);
  });
});
