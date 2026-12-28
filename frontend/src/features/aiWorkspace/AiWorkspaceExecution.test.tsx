import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import { server } from "../../test/server";
import { chooseWorkflow } from "../../test/chooseWorkflow";

// The execution view (pipeline, Agent Workflow panel, questions, results) end to end through the
// workspace, against runs the mock API reports step by step. The basic send flow is covered in
// AiWorkspace.test.tsx.

const PRD_WORKFLOW_NAME = "PRD to Backlog";
const RUNS_URL = "*/projects/:projectId/runs";
const RUN_ID = "33333333-3333-4333-8333-333333333333";
const RUN_URL = `${RUNS_URL}/${RUN_ID}`;
const CREATED_AT = "2026-11-04T10:00:00.000Z";
// Steps of the seeded "PRD to Backlog" workflow: Start, PRD Analysis (agent), Requirement Review,
// User Story Generation (agent), Human Approval, Jira Action, End.
const STEP_ID = (stepNumber: number) => `workflow-prd-to-backlog-step-${stepNumber}`;

afterEach(() => {
  vi.restoreAllMocks();
});

type TestUser = ReturnType<typeof renderApp>["user"];

async function renderWorkspace(path = "/ai-workspace") {
  const rendered = renderApp(path);
  await screen.findByRole(
    "heading",
    { name: "AI Workspace", level: 1 },
    { timeout: FIRST_RENDER_TIMEOUT_MS },
  );
  return rendered;
}

function getMessageBox() {
  return screen.getByRole("textbox", { name: "Describe what you want to accomplish" });
}

async function startRun(user: TestUser, instruction = "Analyze the brief") {
  await chooseWorkflow(user, PRD_WORKFLOW_NAME);
  await user.click(getMessageBox());
  await user.clear(getMessageBox());
  await user.paste(instruction);
  await user.click(screen.getByRole("button", { name: "Send" }));
}

interface JournalSeed {
  sequence: number;
  type: string;
  stepNumber?: number;
  seconds: number;
  state?: Record<string, string>;
}

function toJournal(seeds: readonly JournalSeed[]) {
  return seeds.map((seed) => ({
    sequence: seed.sequence,
    type: seed.type,
    timestamp: new Date(Date.parse(CREATED_AT) + seed.seconds * 1000).toISOString(),
    data: {
      ...(seed.stepNumber ? { stepId: STEP_ID(seed.stepNumber) } : {}),
      ...(seed.state ? { state: JSON.stringify(seed.state) } : {}),
    },
  }));
}

interface ServedRun {
  /** What the backend reports; tests change it to move the run on. */
  status: string;
  currentStep: string | null;
  /** Any event's data, not only steps' (e.g. a question's `inputId`). */
  journal: Array<{
    sequence: number;
    type: string;
    timestamp: string;
    data: Record<string, string>;
  }>;
  cancelRequests: number;
}

/** Serves one run whose state the test controls, and records cancel requests. */
function serveRun(initial: Partial<ServedRun> & { cancelStatus?: number }) {
  const run: ServedRun = {
    status: "Running",
    currentStep: STEP_ID(3),
    journal: [],
    cancelRequests: 0,
    ...initial,
  };
  const snapshot = () => ({
    id: RUN_ID,
    projectId: "project-healthcare-claims",
    workflowId: "workflow-prd-to-backlog",
    status: run.status,
    currentStep: run.currentStep,
    createdAt: CREATED_AT,
    updatedAt: new Date(Date.parse(CREATED_AT) + 90_000).toISOString(),
  });
  server.use(
    http.post(RUNS_URL, () => HttpResponse.json(snapshot(), { status: 202 })),
    http.get(RUN_URL, () => HttpResponse.json(snapshot())),
    http.get(`${RUN_URL}/journal`, ({ request }) => {
      const after = Number(new URL(request.url).searchParams.get("after") ?? 0);
      return HttpResponse.json(run.journal.filter((entry) => entry.sequence > after));
    }),
    http.get(`${RUN_URL}/artifacts`, () => HttpResponse.json([])),
    http.post(`${RUN_URL}/cancel`, () => {
      run.cancelRequests += 1;
      if (initial.cancelStatus && initial.cancelStatus >= 400) {
        return HttpResponse.json(
          { title: "The run cannot be cancelled.", status: initial.cancelStatus, code: "conflict" },
          { status: initial.cancelStatus, headers: { "Content-Type": "application/problem+json" } },
        );
      }
      run.status = "Cancelled";
      return new HttpResponse(null, { status: 200 });
    }),
  );
  return run;
}

const TWO_STEPS_DONE = toJournal([
  { sequence: 1, type: "RunStarted", seconds: 0 },
  { sequence: 2, type: "StepCompleted", stepNumber: 1, seconds: 10 },
  {
    sequence: 3,
    type: "StepCompleted",
    stepNumber: 2,
    seconds: 70,
    state: { analysis: "Found 42 requirements.\nSecond line." },
  },
]);

/** Ends the polling a running test leaves behind. */
async function endConversation(user: TestUser) {
  await user.click(screen.getByRole("button", { name: "New chat" }));
}

describe("the pipeline and the Agent Workflow panel", () => {
  it("show the workflow's steps and their agents while the run is still starting", async () => {
    let releaseStart: () => void = () => undefined;
    const startGate = new Promise<void>((resolve) => {
      releaseStart = resolve;
    });
    serveRun({ journal: TWO_STEPS_DONE });
    server.use(http.post(RUNS_URL, () => startGate));
    const { user } = await renderWorkspace();

    await startRun(user);

    // No run exists yet, but the steps are known: all queued, none of the page header around them.
    const pipeline = await screen.findByRole("region", { name: "PRD to Backlog progress" });
    expect(await within(pipeline).findAllByRole("button")).toHaveLength(7);
    expect(
      within(pipeline).getByRole("button", { name: "PRD Analysis: Queued. Show details" }),
    ).toBeInTheDocument();
    expect(within(pipeline).getByText("Starting")).toBeInTheDocument();
    const panel = screen.getByRole("complementary", { name: "Agent Workflow" });
    expect(within(panel).getAllByRole("listitem")).toHaveLength(7);
    expect(within(panel).queryByRole("button", { name: "Cancel execution" })).toBeNull();
    expect(screen.queryByText(/Track each agent as it works/)).not.toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Breadcrumb" })).not.toBeInTheDocument();

    releaseStart();
    // Once the backend accepts the run the same steps carry on with its progress.
    expect(
      await within(pipeline).findByRole("button", { name: /^PRD Analysis: Completed/ }),
    ).toBeInTheDocument();
    await endConversation(user);
  });

  it("appear only once a message is sent, and the chat box moves under the conversation", async () => {
    serveRun({ journal: TWO_STEPS_DONE });
    const { user } = await renderWorkspace();

    expect(screen.queryByRole("region", { name: /execution$/ })).not.toBeInTheDocument();
    expect(getMessageBox()).toHaveAttribute(
      "placeholder",
      "Describe what you want to accomplish...",
    );

    await startRun(user);

    // There is no side panel: the whole run lives in the conversation.
    expect(screen.queryByRole("complementary", { name: "Agent Workflow" })).not.toBeInTheDocument();
    // The run is a card in the conversation, not a pipeline above it.
    expect(await screen.findByRole("region", { name: "PRD to Backlog execution" })).toBeVisible();
    expect(
      screen.queryByRole("region", { name: "PRD to Backlog progress" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/What would you like to work on/)).not.toBeInTheDocument();
    expect(
      screen.queryByText("No workflows are available for this project."),
    ).not.toBeInTheDocument();
    // The chat box is the same one as on the landing: the project is chosen in the top bar only.
    expect(getMessageBox()).toHaveAttribute(
      "placeholder",
      "Describe what you want to accomplish...",
    );
    expect(screen.queryByRole("button", { name: "Choose project context" })).toBeNull();
    expect(
      screen.queryByText("Healthcare Claims Platform", { selector: ".projectChip" }),
    ).not.toBeInTheDocument();
    expect(getMessageBox()).toHaveFocus();
    await endConversation(user);
  });

  it("show every step of the workflow with its status, time and what it produced", async () => {
    serveRun({ journal: TWO_STEPS_DONE });
    const { user } = await renderWorkspace();
    await startRun(user);

    const pipeline = await screen.findByRole("region", { name: "PRD to Backlog progress" });
    // The steps appear once the workflow's definition has been read.
    expect(await within(pipeline).findAllByRole("button")).toHaveLength(7);
    expect(
      within(pipeline).getByRole("button", { name: "PRD Analysis: Completed. Show details" }),
    ).toBeInTheDocument();
    expect(
      within(pipeline).getByRole("button", { name: "Requirement Review: Running. Show details" }),
    ).toBeInTheDocument();
    expect(
      within(pipeline).getByRole("button", { name: "Jira Action: Queued. Show details" }),
    ).toBeInTheDocument();
    // Times come from the journal's timestamps: 10s for the first step, then 60s.
    expect(within(pipeline).getByText("10s")).toBeInTheDocument();
    expect(within(pipeline).getByText("1m 0s")).toBeInTheDocument();

    const panel = screen.getByRole("complementary", { name: "Agent Workflow" });
    expect(within(panel).getByText("2 of 7 steps completed")).toBeInTheDocument();
    expect(within(panel).getAllByRole("listitem")).toHaveLength(7);
    expect(within(panel).getByText("Running")).toBeInTheDocument();
    expect(screen.queryByText(/^EX-/)).not.toBeInTheDocument();

    expect(screen.getByText("Start completed. Starting PRD Analyst Agent.")).toBeInTheDocument();
    expect(
      within(screen.getByRole("log", { name: "Conversation" })).getByText(
        "Requirement Review is working...",
      ),
    ).toBeInTheDocument();
    await endConversation(user);
  });

  it("outline the step chosen in the pipeline", async () => {
    serveRun({ journal: TWO_STEPS_DONE });
    const { user } = await renderWorkspace();
    await startRun(user);
    const pipeline = await screen.findByRole("region", { name: "PRD to Backlog progress" });
    const stepButton = await within(pipeline).findByRole("button", {
      name: "PRD Analysis: Completed. Show details",
    });

    expect(stepButton).toHaveAttribute("aria-pressed", "false");
    await user.click(stepButton);

    expect(stepButton).toHaveAttribute("aria-pressed", "true");
    await endConversation(user);
  });

  it("list the journal entries recorded for a step in View Logs", async () => {
    serveRun({ journal: TWO_STEPS_DONE });
    const { user } = await renderWorkspace();
    await startRun(user);
    await screen.findByRole("region", { name: "PRD to Backlog progress" });

    await user.click(
      await screen.findByRole("button", { name: "View logs for PRD Analyst Agent" }),
    );

    const dialog = await screen.findByRole("dialog", { name: "PRD Analyst Agent logs" });
    expect(within(dialog).getByText("StepCompleted")).toBeInTheDocument();
    expect(within(dialog).getByText(/Found 42 requirements/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await endConversation(user);
  });

  it("say so when a step has no log entries", async () => {
    serveRun({ journal: TWO_STEPS_DONE });
    const { user } = await renderWorkspace();
    await startRun(user);
    await screen.findByRole("region", { name: "PRD to Backlog progress" });

    await user.click(
      await screen.findByRole("button", { name: "View logs for Requirement Review" }),
    );

    const dialog = await screen.findByRole("dialog", { name: "Requirement Review logs" });
    expect(
      within(dialog).getByText(/No log entries are recorded for this step/),
    ).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await endConversation(user);
  });
});

describe("cancelling an execution", () => {
  it("asks first, then cancels through the backend and shows the run as cancelled", async () => {
    const run = serveRun({ journal: TWO_STEPS_DONE });
    const { user } = await renderWorkspace();
    await startRun(user);
    const panel = await screen.findByRole("region", { name: "PRD to Backlog execution" });

    await user.click(within(panel).getByRole("button", { name: "Cancel execution" }));
    const dialog = await screen.findByRole("dialog", { name: "Cancel this execution?" });
    await user.click(within(dialog).getByRole("button", { name: "Keep running" }));
    expect(run.cancelRequests).toBe(0);

    await user.click(within(panel).getByRole("button", { name: "Cancel execution" }));
    await user.click(
      within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel execution" }),
    );

    await waitFor(() => expect(run.cancelRequests).toBe(1));
    // The card only says "cancelled" once the backend's own status says so.
    expect(
      await within(screen.getByRole("log", { name: "Conversation" })).findByText(
        /The workflow was cancelled before it finished\./,
        undefined,
        { timeout: 6000 },
      ),
    ).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: /Cancelled/ })).toBeInTheDocument();
    expect(
      within(panel).queryByRole("button", { name: "Cancel execution" }),
    ).not.toBeInTheDocument();
  }, 20_000);

  it("reports a refused cancellation and keeps the run going", async () => {
    const run = serveRun({ journal: TWO_STEPS_DONE, cancelStatus: 409 });
    const { user } = await renderWorkspace();
    await startRun(user);
    const panel = await screen.findByRole("region", { name: "PRD to Backlog execution" });

    await user.click(within(panel).getByRole("button", { name: "Cancel execution" }));
    await user.click(
      within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel execution" }),
    );

    expect(await screen.findByText(/The workflow could not be cancelled/)).toBeInTheDocument();
    expect(run.cancelRequests).toBe(1);
    expect(within(panel).getAllByText("Running").length).toBeGreaterThan(0);
    expect(within(panel).getByRole("button", { name: "Cancel execution" })).toBeEnabled();
    await endConversation(user);
  });
});

describe("a step that needs a person", () => {
  const QUESTION = {
    sequence: 4,
    type: "HumanInputRequested",
    timestamp: new Date(Date.parse(CREATED_AT) + 80_000).toISOString(),
    data: {
      inputId: "input-1",
      agentId: "",
      question: "How should duplicate claims be handled?",
      context: "Missing from the brief: duplicate handling.",
    },
  };
  const WAITING = {
    status: "AwaitingInput",
    currentStep: STEP_ID(3),
    journal: [...TWO_STEPS_DONE, QUESTION],
  };
  const FINISHED = toJournal([
    { sequence: 6, type: "StepCompleted", stepNumber: 7, seconds: 100, state: { final: "Done." } },
  ]);

  /** Accepts answers (`HumanInputRequest`) as the backend does, then lets the run finish. */
  function acceptAnswers(run: ServedRun, status = 200) {
    const answers: Array<{ inputId: string; body: unknown }> = [];
    server.use(
      http.post(`${RUN_URL}/inputs/:inputId`, async ({ params, request }) => {
        if (status >= 400) {
          return HttpResponse.json(
            { title: "Forbidden", status },
            { status, headers: { "Content-Type": "application/problem+json" } },
          );
        }
        answers.push({ inputId: String(params.inputId), body: await request.json() });
        run.journal = [
          ...run.journal,
          { ...QUESTION, sequence: 5, type: "HumanInputProvided", data: { inputId: "input-1" } },
          ...FINISHED,
        ];
        run.status = "Completed";
        run.currentStep = null;
        return HttpResponse.json({ inputId: params.inputId, status: "Provided" });
      }),
    );
    return answers;
  }

  it("shows the waiting step, the agent's question and a reply box addressed to it", async () => {
    serveRun(WAITING);
    const { user } = await renderWorkspace();
    await startRun(user);

    const pipeline = await screen.findByRole("region", { name: "PRD to Backlog progress" });
    expect(
      await within(pipeline).findByRole("button", {
        name: "Requirement Review: Needs Input. Show details",
      }),
    ).toBeInTheDocument();
    const panel = screen.getByRole("complementary", { name: "Agent Workflow" });
    expect(within(panel).getByText("Awaiting Human Input")).toBeInTheDocument();
    expect(within(panel).getByText(/Workflow paused/)).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Respond in chat" })).toBeInTheDocument();

    const question = await screen.findByRole("article", { name: "Requirement Review" });
    expect(within(question).getByText("Needs Input")).toBeInTheDocument();
    expect(within(question).getByText("How should duplicate claims be handled?")).toBeVisible();
    expect(within(question).getByText("Missing from the brief: duplicate handling.")).toBeVisible();
    expect(screen.getByText("Replying to")).toBeInTheDocument();
    expect(getMessageBox()).toHaveAttribute("placeholder", "Reply with the missing information...");
    await endConversation(user);
  });

  it("delivers the answer to the agent that asked, and follows the run on to its result", async () => {
    const run = serveRun(WAITING);
    const answers = acceptAnswers(run);
    const { user } = await renderWorkspace();
    await startRun(user);

    const question = await screen.findByRole("article", { name: "Requirement Review" });
    await user.click(within(question).getByRole("textbox", { name: /Your response/ }));
    await user.paste("Send them to manual review.");
    await user.click(within(question).getByRole("button", { name: "Submit information" }));

    await waitFor(() =>
      expect(answers).toEqual([
        {
          inputId: "input-1",
          body: { selectedOptions: [], response: "Send them to manual review." },
        },
      ]),
    );
    const conversation = screen.getByRole("log", { name: "Conversation" });
    expect(within(conversation).getByText("Send them to manual review.")).toBeInTheDocument();
    expect(
      (await within(conversation).findAllByText("Done.", undefined, { timeout: 8_000 })).length,
    ).toBeGreaterThan(0);
  }, 30_000);

  it("answers the open question with a reply typed in the message box", async () => {
    const run = serveRun(WAITING);
    const answers = acceptAnswers(run);
    const { user } = await renderWorkspace();
    await startRun(user);
    await screen.findByRole("article", { name: "Requirement Review" });

    await user.click(getMessageBox());
    await user.paste("Route them to manual review.");
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() =>
      expect(answers).toEqual([
        {
          inputId: "input-1",
          body: { selectedOptions: [], response: "Route them to manual review." },
        },
      ]),
    );
    await endConversation(user);
  });

  it("explains a missing answer permission and keeps the answer in the box", async () => {
    const run = serveRun(WAITING);
    acceptAnswers(run, 403);
    const { user } = await renderWorkspace();
    await startRun(user);
    const question = await screen.findByRole("article", { name: "Requirement Review" });

    await user.click(within(question).getByRole("textbox", { name: /Your response/ }));
    await user.paste("Flag duplicates for manual review.");
    await user.click(within(question).getByRole("button", { name: "Submit information" }));

    expect(await within(question).findByText(/run\.input permission/)).toBeVisible();
    expect(within(question).getByRole("textbox", { name: /Your response/ })).toHaveValue(
      "Flag duplicates for manual review.",
    );
    // Nothing was accepted, so nothing is shown as sent.
    expect(
      within(screen.getByRole("log", { name: "Conversation" })).queryByText(
        "Flag duplicates for manual review.",
        { selector: "p" },
      ),
    ).not.toBeInTheDocument();
    await endConversation(user);
  });

  it("asks an empty answer to be filled in", async () => {
    serveRun(WAITING);
    const { user } = await renderWorkspace();
    await startRun(user);
    const question = await screen.findByRole("article", { name: "Requirement Review" });

    await user.click(within(question).getByRole("button", { name: "Submit information" }));

    expect(await within(question).findByRole("alert")).toHaveTextContent(
      "Write your answer or attach a document before submitting.",
    );
    await endConversation(user);
  });

  it("says the run is waiting for a person until the request itself has been read", async () => {
    serveRun({ ...WAITING, journal: TWO_STEPS_DONE });
    const { user } = await renderWorkspace();
    await startRun(user);

    const waiting = await screen.findByRole("article", { name: "Requirement Review" });
    expect(
      within(waiting).getByText(
        "Requirement Review is waiting for a person before it can continue.",
      ),
    ).toBeVisible();
    expect(within(waiting).queryByRole("textbox")).not.toBeInTheDocument();
    await endConversation(user);
  });
});

describe("results", () => {
  const REQUIREMENTS_OUTPUT = JSON.stringify({
    title: "Requirements summary",
    requirements: [
      { id: "REQ-01", text: "Members submit claims.", priority: "High", flags: [] },
      { id: "REQ-04", text: "Duplicates are routed.", priority: "Medium", flags: ["Gap"] },
    ],
  });

  function serveCompletedRequirements() {
    serveRun({
      status: "Completed",
      currentStep: null,
      journal: toJournal([
        { sequence: 1, type: "RunStarted", seconds: 0 },
        {
          sequence: 2,
          type: "StepCompleted",
          stepNumber: 7,
          seconds: 20,
          state: { requirements: REQUIREMENTS_OUTPUT },
        },
      ]),
    });
  }

  it("show a structured result as a table with its flags", async () => {
    serveCompletedRequirements();
    const { user } = await renderWorkspace();
    await startRun(user);

    const result = await screen.findByRole("region", { name: "Requirements summary" });
    expect(within(result).getByText("2 requirements · 1 flagged")).toBeInTheDocument();
    expect(within(result).getByText("REQ-01")).toBeInTheDocument();
    expect(within(result).getByText("High")).toBeInTheDocument();
    expect(within(result).getByText("Gap")).toBeInTheDocument();
    expect(await screen.findByText(/All 7 steps finished/, { selector: "p" })).toBeInTheDocument();
    // The panel of a finished run offers nothing to cancel.
    expect(screen.queryByRole("button", { name: "Cancel execution" })).not.toBeInTheDocument();
  });

  it("download the table as a CSV file", async () => {
    serveCompletedRequirements();
    const createObjectUrl = vi.fn(() => "blob:csv");
    Object.assign(URL, { createObjectURL: createObjectUrl, revokeObjectURL: vi.fn() });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    const { user } = await renderWorkspace();
    await startRun(user);
    await screen.findByRole("region", { name: "Requirements summary" });

    await user.click(screen.getByRole("button", { name: "Download CSV" }));

    expect(click).toHaveBeenCalledTimes(1);
    const savedFile = createObjectUrl.mock.calls[0] as unknown as [Blob];
    expect(savedFile[0].type).toBe("text/csv;charset=utf-8");
    const csvText = await new Promise<string>((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.readAsText(savedFile[0]);
    });
    expect(csvText).toContain("REQ-01,Members submit claims.,High,");
    expect(csvText).toContain("REQ-04,Duplicates are routed.,Medium,Gap");
  });

  it("do not report an edited requirement as saved while the backend cannot save it", async () => {
    serveCompletedRequirements();
    const { user } = await renderWorkspace();
    await startRun(user);
    const result = await screen.findByRole("region", { name: "Requirements summary" });

    await user.click(within(result).getByRole("button", { name: "Edit REQ-01" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit REQ-01" });
    await user.clear(within(dialog).getByRole("textbox", { name: /Requirement/ }));
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await within(dialog).findByText("Describe the requirement.")).toBeInTheDocument();

    await user.type(within(dialog).getByRole("textbox", { name: /Requirement/ }), "Changed text.");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));

    expect(
      await within(dialog).findByText(/Saving requirement changes isn't available yet/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/REQ-01 was saved/)).not.toBeInTheDocument();
    // The table still shows the original: nothing was changed.
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(within(result).getByText("Members submit claims.")).toBeInTheDocument();
  });

  it("take the person to History from the result", async () => {
    serveCompletedRequirements();
    const { user, router } = await renderWorkspace();
    await startRun(user);
    await screen.findByRole("region", { name: "Requirements summary" });

    await user.click(screen.getByRole("button", { name: "View in History" }));

    expect(router.state.location.pathname).toBe("/history");
  });
});

describe("the top bar search", () => {
  it("is on the workflow view, says it is not connected, and is not on other screens", async () => {
    serveRun({ journal: TWO_STEPS_DONE });
    const { user } = await renderWorkspace();
    expect(screen.queryByRole("search")).not.toBeInTheDocument();
    await startRun(user);

    const search = await screen.findByRole("search");
    await user.type(within(search).getByRole("searchbox"), "claims{Enter}");
    expect(await screen.findByText(/Global search isn't available yet/)).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: "Agents" }));
    await screen.findByRole("heading", { name: "Agents", level: 1 });
    expect(screen.queryByRole("search")).not.toBeInTheDocument();
  });
});
