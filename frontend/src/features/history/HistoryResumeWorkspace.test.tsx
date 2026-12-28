import { act, screen, waitFor, within } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  MOCK_COMPLETED_RUN_ID,
  MOCK_FAILED_RUN_ID,
  MOCK_HISTORY_WORKFLOW_ID,
} from "../../test/mocks/historyMockData";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import { server } from "../../test/server";
import type { DocumentServices } from "../aiWorkspace/documents/documentPipeline";
import { registerDocumentServices } from "../aiWorkspace/documents/documentServices";
import { registerRunEventSource } from "../aiWorkspace/liveActivity/runEventSource";
import { summarizeActivity } from "../aiWorkspace/liveActivity/runActivity";
import { requestSubmitted } from "../aiWorkspace/store/aiWorkspaceSlice";

// A run resumed on History runs in the AI Workspace. The History side of resuming (offers and
// refusals) is covered in HistoryResume.test.tsx.

const RUNS_LIST_PATH = "*/api/projects/:projectId/workflows/:workflowId/runs";
const WORKFLOW_PATH = `*/api/projects/:projectId/workflows/${MOCK_HISTORY_WORKFLOW_ID}`;
const START_PATH = "*/api/projects/:projectId/runs";
const RUN_PATH = `${START_PATH}/:runId`;
/** The workspace polls every two seconds; a test that waits for the run to end needs longer. */
const POLL_TIMEOUT_MS = 12_000;
const INSTRUCTION =
  "Turn the claims PRD into user stories.\n\nAttached documents:\n- PRD_Claims.pdf (document_id: doc-1)";

afterEach(() => {
  vi.restoreAllMocks();
  registerDocumentServices(null);
  registerRunEventSource(null);
});

function entry(sequence: number, type: string, data: Record<string, string> = {}) {
  return { sequence, type, timestamp: `2026-11-02T10:00:0${sequence % 10}Z`, data };
}

/** The first step finished; the second failed, and has been started again by the resume. */
const JOURNAL_WHILE_RESUMED = [
  entry(1, "RunSubmitted", { instruction: INSTRUCTION }),
  entry(2, "StepStarted", { stepId: "analyze" }),
  entry(3, "StepCompleted", {
    stepId: "analyze",
    state: JSON.stringify({ analysis: "Three epics found." }),
  }),
  entry(4, "StepStarted", { stepId: "stories" }),
  entry(5, "StepFailed", { stepId: "stories", code: "agent.timeout" }),
  entry(6, "RunFailed", { code: "agent.timeout" }),
  entry(7, "RunResumed"),
  entry(8, "StepStarted", { stepId: "stories" }),
];

const JOURNAL_AT_THE_END = [
  ...JOURNAL_WHILE_RESUMED,
  entry(9, "StepCompleted", {
    stepId: "stories",
    state: JSON.stringify({ analysis: "Three epics found.", stories: "All stories written." }),
  }),
  entry(10, "RunCompleted"),
];

function listedRun(id: string) {
  return {
    id,
    status: "Failed",
    currentStep: "stories",
    runBy: "subject-raj.patel",
    duration: "00:00:03",
    createdAt: "2026-11-02T10:00:00Z",
    updatedAt: "2026-11-02T10:00:04Z",
    canResume: true,
  };
}

/** A two-step workflow with one failed run that works again once it is resumed. */
function serveResumableRun({ listedRunIds = [MOCK_FAILED_RUN_ID] } = {}) {
  const resumes: string[] = [];
  const startedRuns: { workflowId: string; instruction: string }[] = [];
  const backend = { isFinished: false };
  server.use(
    http.get(RUNS_LIST_PATH, () => HttpResponse.json(listedRunIds.map(listedRun))),
    http.get(WORKFLOW_PATH, () =>
      HttpResponse.json({
        id: MOCK_HISTORY_WORKFLOW_ID,
        name: "PRD to Backlog",
        status: "Active",
        entryStepId: "analyze",
        steps: [
          { stepId: "analyze", type: "Agent", objective: "Analyze PRD", nextStepId: "stories" },
          { stepId: "stories", type: "Agent", objective: "Write stories", nextStepId: null },
        ],
      }),
    ),
    http.post(`${RUN_PATH}/resume`, ({ params }) => {
      resumes.push(String(params.runId));
      return HttpResponse.json(
        { id: String(params.runId), status: "Running", currentStep: "stories" },
        { status: 202 },
      );
    }),
    http.get(RUN_PATH, ({ params }) =>
      HttpResponse.json({
        id: String(params.runId),
        status: backend.isFinished ? "Completed" : "Running",
        currentStep: "stories",
      }),
    ),
    http.get(`${RUN_PATH}/journal`, ({ request }) => {
      const after = Number(new URL(request.url).searchParams.get("after") ?? 0);
      const journal = backend.isFinished ? JOURNAL_AT_THE_END : JOURNAL_WHILE_RESUMED;
      return HttpResponse.json(journal.filter((journalEntry) => journalEntry.sequence > after));
    }),
    http.get(`${RUN_PATH}/artifacts`, () => HttpResponse.json([])),
    http.post(START_PATH, async ({ request }) => {
      startedRuns.push((await request.json()) as (typeof startedRuns)[number]);
      return HttpResponse.json({ title: "Not needed" }, { status: 500 });
    }),
  );
  return { resumes, startedRuns, backend };
}

type TestUser = ReturnType<typeof renderApp>["user"];

async function openRunsTable(user: TestUser) {
  await user.click(await screen.findByRole("button", { name: /PRD to Backlog/ }));
  return screen.findByRole("table", { name: "Runs of PRD to Backlog" });
}

async function resumeFirstRun(user: TestUser) {
  const table = await openRunsTable(user);
  await user.click(within(table).getAllByRole("button", { name: /Resume run/ })[0]);
}

function findConversation() {
  return screen.findByRole("log", { name: "Conversation" }, { timeout: FIRST_RENDER_TIMEOUT_MS });
}

describe("History: a resumed run in the AI Workspace", () => {
  it(
    "runs there from the step that failed, with the finished step still done, to its result",
    async () => {
      const { resumes, startedRuns, backend } = serveResumableRun();
      const { user, router } = renderApp("/history");

      await resumeFirstRun(user);

      const conversation = within(await findConversation());
      expect(router.state.location.pathname).toBe("/ai-workspace");
      // What the run was asked, without the document list appended to it.
      expect(conversation.getByText("Turn the claims PRD into user stories.")).toBeInTheDocument();
      expect(
        await screen.findByRole("button", { name: "Analyze PRD: Completed. Show details" }),
      ).toBeInTheDocument();
      expect(
        screen.getByRole("button", { name: /^Write stories: (Retrying|Running)\. Show details$/ }),
      ).toBeInTheDocument();
      // It is working: nothing else can be sent meanwhile.
      expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();

      backend.isFinished = true;

      expect(
        await conversation.findByText(/All stories written\./, {}, { timeout: POLL_TIMEOUT_MS }),
      ).toBeInTheDocument();
      expect(
        screen.getByRole("button", { name: "Write stories: Completed. Show details" }),
      ).toBeInTheDocument();
      expect(resumes).toEqual([MOCK_FAILED_RUN_ID]);
      expect(startedRuns).toHaveLength(0);
    },
    POLL_TIMEOUT_MS * 2,
  );

  it(
    "sends a follow-up to the same workflow, with the run's documents",
    async () => {
      registerDocumentServices({} as DocumentServices);
      vi.spyOn(console, "error").mockImplementation(() => undefined);
      const { startedRuns, backend } = serveResumableRun();
      backend.isFinished = true;
      const { user } = renderApp("/history");
      await resumeFirstRun(user);
      const conversation = within(await findConversation());
      await conversation.findByText(/All stories written\./, {}, { timeout: POLL_TIMEOUT_MS });

      await user.click(
        screen.getByRole("textbox", { name: "Describe what you want to accomplish" }),
      );
      await user.paste("Now add acceptance criteria.");
      await user.click(screen.getByRole("button", { name: "Send" }));

      await waitFor(() => expect(startedRuns).toHaveLength(1));
      expect(startedRuns[0].workflowId).toBe(MOCK_HISTORY_WORKFLOW_ID);
      expect(startedRuns[0].instruction).toContain("Now add acceptance criteria.");
      expect(startedRuns[0].instruction).toContain("PRD_Claims.pdf (document_id: doc-1)");
    },
    POLL_TIMEOUT_MS * 2,
  );

  it("shows what the finished steps did before the live source reports anything", async () => {
    serveResumableRun();
    // The live hub only sends what happens after subscribing: here, nothing yet.
    registerRunEventSource({
      follow: (_run, _listener, _signal, finished) => finished,
    });
    const { user, store } = renderApp("/history");

    await resumeFirstRun(user);
    await findConversation();

    const events = store.getState().aiWorkspace.liveActivity?.events ?? [];
    expect(events.map((event) => [event.kind, event.stepId])).toContainEqual([
      "step_completed",
      "analyze",
    ]);
  });

  it("does not show the earlier failure as current when the resume isn't journaled yet", async () => {
    serveResumableRun();
    // Read straight after the resume: the journal still ends with the failure.
    server.use(
      http.get(`${RUN_PATH}/journal`, ({ request }) => {
        const after = Number(new URL(request.url).searchParams.get("after") ?? 0);
        return HttpResponse.json(
          JOURNAL_WHILE_RESUMED.slice(0, 6).filter(({ sequence }) => sequence > after),
        );
      }),
    );
    registerRunEventSource({
      follow: (_run, _listener, _signal, finished) => finished,
    });
    const { user, store } = renderApp("/history");

    await resumeFirstRun(user);
    await findConversation();

    const events = store.getState().aiWorkspace.liveActivity?.events ?? [];
    expect(events.length).toBeGreaterThan(0);
    expect(summarizeActivity(events).status).toBe("running");
    expect(
      await screen.findByRole("button", { name: "Write stories: Retrying. Show details" }),
    ).toBeInTheDocument();
  });

  it("shows the finished steps as done before the workspace has read anything itself", async () => {
    serveResumableRun();
    let journalReads = 0;
    // History's read answers; the workspace's own reads are still on their way.
    server.use(
      http.get(`${RUN_PATH}/journal`, async ({ request }) => {
        journalReads += 1;
        if (journalReads > 2) await delay("infinite");
        const after = Number(new URL(request.url).searchParams.get("after") ?? 0);
        return HttpResponse.json(JOURNAL_WHILE_RESUMED.filter(({ sequence }) => sequence > after));
      }),
    );
    const { user } = renderApp("/history");

    await resumeFirstRun(user);
    await findConversation();

    expect(
      await screen.findByRole("button", { name: "Analyze PRD: Completed. Show details" }),
    ).toBeInTheDocument();
  });

  it("still follows the run when its request can't be read from the journal", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveResumableRun();
    server.use(
      http.get(`${RUN_PATH}/journal`, () => HttpResponse.json({ title: "no" }, { status: 500 })),
    );
    const { user, router } = renderApp("/history");

    await resumeFirstRun(user);

    const conversation = within(await findConversation());
    expect(router.state.location.pathname).toBe("/ai-workspace");
    expect(conversation.getByText("Resume the PRD to Backlog run.")).toBeInTheDocument();
  });

  it("does not resume while the AI Workspace is working on another request", async () => {
    const { resumes } = serveResumableRun();
    const { user, router, store } = renderApp("/history");
    const table = await openRunsTable(user);
    act(() => {
      store.dispatch(requestSubmitted({ text: "Another request", attachments: [] }));
    });

    await user.click(within(table).getByRole("button", { name: /Resume run/ }));

    expect(
      await screen.findByText(/The AI Workspace is still working on another run/),
    ).toBeInTheDocument();
    expect(resumes).toHaveLength(0);
    expect(router.state.location.pathname).toBe("/history");
    expect(store.getState().aiWorkspace.messages).toHaveLength(1);
  });

  it("holds the other runs' Resume while one is being resumed", async () => {
    const { resumes } = serveResumableRun({
      listedRunIds: [MOCK_FAILED_RUN_ID, MOCK_COMPLETED_RUN_ID],
    });
    server.use(
      http.post(`${RUN_PATH}/resume`, async ({ params }) => {
        resumes.push(String(params.runId));
        await delay(300);
        return new HttpResponse(null, { status: 202 });
      }),
    );
    const { user, router } = renderApp("/history");
    const table = await openRunsTable(user);
    const [first, second] = within(table).getAllByRole("button", { name: /Resume run/ });

    await user.click(first);

    expect(second).toBeDisabled();
    await user.click(second);
    await waitFor(() => expect(router.state.location.pathname).toBe("/ai-workspace"));
    expect(resumes).toEqual([MOCK_FAILED_RUN_ID]);
  });

  it("does not pull someone back who left History while the run was being resumed", async () => {
    const { resumes } = serveResumableRun();
    server.use(
      http.post(`${RUN_PATH}/resume`, async ({ params }) => {
        resumes.push(String(params.runId));
        await delay(300);
        return new HttpResponse(null, { status: 202 });
      }),
    );
    const { user, router, store } = renderApp("/history");
    await resumeFirstRun(user);

    await act(() => router.navigate("/documents"));

    // The run is still handed to the AI Workspace, ready when they go there.
    await waitFor(() => expect(store.getState().aiWorkspace.messages).toHaveLength(2));
    expect(router.state.location.pathname).toBe("/documents");
  });
});
