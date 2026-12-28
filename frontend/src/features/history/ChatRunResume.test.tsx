import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { MOCK_HISTORY_WORKFLOW_ID } from "../../test/mocks/historyMockData";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import { server } from "../../test/server";
import { chooseWorkflow } from "../../test/chooseWorkflow";

// A run started in the AI Workspace that fails there can be resumed from the chat or from History.

const START_PATH = "*/api/projects/:projectId/runs";
const RUN_PATH = `${START_PATH}/:runId`;
const RUN_ID = "44444444-dddd-4ddd-8ddd-000000000004";
const OLD_QUESTION = "Which audience, asked before the failure?";
const NEW_QUESTION = "Which audience, asked after the resume?";

function entry(sequence: number, type: string, data: Record<string, string> = {}) {
  return { sequence, type, timestamp: "2026-11-02T10:00:00Z", data };
}

function question(sequence: number, inputId: string, text: string) {
  return entry(sequence, "HumanInputRequested", { inputId, stepId: "stories", question: text });
}

/** The agent asked, nobody answered in time, and the run failed; as the backend journals it. */
const FAILED_JOURNAL = [
  entry(1, "RunSubmitted", { instruction: "Write the stories." }),
  entry(2, "StepStarted", { stepId: "analyze" }),
  entry(3, "StepCompleted", { stepId: "analyze", state: JSON.stringify({ analysis: "Done." }) }),
  entry(4, "StepStarted", { stepId: "stories" }),
  question(5, "question-before", OLD_QUESTION),
  entry(6, "StepFailed", { stepId: "stories", code: "agent.timeout" }),
  entry(7, "RunFailed", { code: "agent.timeout" }),
];

const RESUMED_JOURNAL = [
  ...FAILED_JOURNAL,
  entry(8, "RunResumed"),
  entry(9, "RunStarted"),
  entry(10, "StepStarted", { stepId: "stories" }),
  question(11, "question-after", NEW_QUESTION),
];

/** A run that fails when started from the chat and asks again once it is resumed. */
function serveRunThatFailsThenAsksAgain() {
  const resumes: string[] = [];
  const starts: string[] = [];
  const isResumed = () => resumes.length > 0;
  const snapshot = () => ({
    id: RUN_ID,
    status: isResumed() ? "AwaitingInput" : "Failed",
    currentStep: "stories",
    canResume: !isResumed(),
  });
  server.use(
    http.post(START_PATH, () => {
      starts.push("start");
      return HttpResponse.json(
        { id: RUN_ID, status: "Running", currentStep: null },
        { status: 202 },
      );
    }),
    http.post(`${RUN_PATH}/resume`, () => {
      resumes.push(RUN_ID);
      return HttpResponse.json(
        { id: RUN_ID, status: "Pending", currentStep: "stories" },
        { status: 202 },
      );
    }),
    http.get(RUN_PATH, () => HttpResponse.json(snapshot())),
    http.get(`${RUN_PATH}/journal`, ({ request }) => {
      const after = Number(new URL(request.url).searchParams.get("after") ?? 0);
      const journal = isResumed() ? RESUMED_JOURNAL : FAILED_JOURNAL;
      return HttpResponse.json(journal.filter(({ sequence }) => sequence > after));
    }),
    http.get(`${RUN_PATH}/artifacts`, () => HttpResponse.json([])),
    http.get("*/api/projects/:projectId/workflows/:workflowId/runs", () =>
      HttpResponse.json(
        starts.length === 0
          ? []
          : [
              {
                ...snapshot(),
                runBy: "subject-raj.patel",
                duration: "00:00:03",
                createdAt: "2026-11-02T10:00:00Z",
                updatedAt: "2026-11-02T10:00:04Z",
              },
            ],
      ),
    ),
  );
  return { resumes, starts };
}

async function runWorkflowUntilItFails() {
  const rendered = renderApp("/ai-workspace");
  const { user } = rendered;
  await chooseWorkflow(user, "PRD to Backlog");
  const messageBox = screen.getByRole("textbox", { name: "Describe what you want to accomplish" });
  await user.clear(messageBox);
  await user.click(messageBox);
  await user.paste("Write the stories.");
  await user.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByRole("button", { name: "Resume" }, { timeout: FIRST_RENDER_TIMEOUT_MS });
  return rendered;
}

async function expectOnlyTheNewQuestion() {
  const conversation = within(
    await screen.findByRole("log", { name: "Conversation" }, { timeout: FIRST_RENDER_TIMEOUT_MS }),
  );
  expect(await conversation.findByText(NEW_QUESTION, {}, { timeout: 8_000 })).toBeInTheDocument();
  expect(conversation.queryByText(OLD_QUESTION)).not.toBeInTheDocument();
  expect(document.querySelectorAll("[data-input-request]")).toHaveLength(1);
}

describe("a run that fails in the AI Workspace", () => {
  it("is offered Resume in the chat, which asks only what the new attempt asks", async () => {
    const { resumes, starts } = serveRunThatFailsThenAsksAgain();
    const { user, store } = await runWorkflowUntilItFails();

    await user.click(screen.getByRole("button", { name: "Resume" }));

    await expectOnlyTheNewQuestion();
    expect(resumes).toEqual([RUN_ID]);
    expect(starts).toHaveLength(1);
    expect(
      store.getState().aiWorkspace.messages.filter((message) => message.kind === "run_activity"),
    ).toHaveLength(1);
  }, 30_000);

  it("can be resumed from History instead, continuing the same conversation", async () => {
    const { resumes, starts } = serveRunThatFailsThenAsksAgain();
    const { user, router, store } = await runWorkflowUntilItFails();

    await user.click(screen.getByRole("link", { name: "History" }));
    await user.click(await screen.findByRole("button", { name: new RegExp(`PRD to Backlog`) }));
    await user.click(await screen.findByRole("button", { name: `Resume run ${RUN_ID}` }));

    await waitFor(() => expect(router.state.location.pathname).toBe("/ai-workspace"));
    await expectOnlyTheNewQuestion();
    expect(resumes).toEqual([RUN_ID]);
    expect(starts).toHaveLength(1);
    const { messages } = store.getState().aiWorkspace;
    expect(messages.filter((message) => message.kind === "run_activity")).toHaveLength(1);
    expect(messages.filter((message) => message.kind === "user")).toHaveLength(1);
    // The chat no longer offers to resume what is already running again.
    expect(screen.queryByRole("button", { name: "Resume" })).not.toBeInTheDocument();
    expect(store.getState().aiWorkspace.openedWorkflowId).toBe(MOCK_HISTORY_WORKFLOW_ID);
  }, 30_000);
});
