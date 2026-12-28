import { fireEvent, screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import { server } from "../../test/server";
import { chooseWorkflow } from "../../test/chooseWorkflow";
import type { DocumentServices } from "./documents/documentPipeline";
import { registerDocumentServices } from "./documents/documentServices";
import { parseActivityEvent } from "./liveActivity/runActivity";
import { registerRunEventSource } from "./liveActivity/runEventSource";

// A run that pauses until a person approves a tool call (`AwaitingApproval`): the request read
// from the journal, the decision sent to the backend, and the run carrying on.

const RUNS_URL = "*/projects/:projectId/runs";
const RUN_ID = "44444444-4444-4444-8444-444444444444";
const RUN_URL = `${RUNS_URL}/${RUN_ID}`;
const CREATED_AT = "2026-11-12T10:00:00.000Z";
const STEP_ID = (stepNumber: number) => `workflow-prd-to-backlog-step-${stepNumber}`;
const APPROVAL_ID = "approval-1";

type TestUser = ReturnType<typeof renderApp>["user"];

interface JournalEntry {
  sequence: number;
  type: string;
  timestamp: string;
  data: Record<string, string>;
}

function entry(sequence: number, type: string, data: Record<string, string> = {}): JournalEntry {
  return {
    sequence,
    type,
    timestamp: new Date(Date.parse(CREATED_AT) + sequence * 1000).toISOString(),
    data,
  };
}

const WAITING_JOURNAL = [
  entry(1, "RunStarted"),
  entry(2, "StepCompleted", { stepId: STEP_ID(1) }),
  entry(3, "ApprovalRequested", {
    approvalId: APPROVAL_ID,
    agentId: "agent-prd-analyst",
    toolName: "rag_search",
    arguments: JSON.stringify({ query: "claims eligibility", project_id: "p-1" }),
    status: "Pending",
    runStatus: "AwaitingApproval",
  }),
];

interface ServedRun {
  status: string;
  journal: JournalEntry[];
  decisions: Array<Record<string, unknown>>;
}

/** Serves a run waiting for approval; a decision moves it on as the backend would. */
function serveWaitingRun({ decisionStatus = 202 }: { decisionStatus?: number } = {}) {
  const run: ServedRun = {
    status: "AwaitingApproval",
    journal: [...WAITING_JOURNAL],
    decisions: [],
  };
  const snapshot = () => ({
    id: RUN_ID,
    projectId: "project-healthcare-claims",
    workflowId: "workflow-prd-to-backlog",
    status: run.status,
    currentStep: STEP_ID(2),
    createdAt: CREATED_AT,
    updatedAt: CREATED_AT,
  });
  server.use(
    http.post(RUNS_URL, () => HttpResponse.json(snapshot(), { status: 202 })),
    http.get(RUN_URL, () => HttpResponse.json(snapshot())),
    http.get(`${RUN_URL}/journal`, ({ request }) => {
      const after = Number(new URL(request.url).searchParams.get("after") ?? 0);
      return HttpResponse.json(run.journal.filter((item) => item.sequence > after));
    }),
    http.get(`${RUN_URL}/artifacts`, () => HttpResponse.json([])),
    http.post(`${RUN_URL}/approvals/:approvalId`, async ({ request, params }) => {
      if (decisionStatus >= 400) {
        return HttpResponse.json(
          { title: "Forbidden", status: decisionStatus },
          { status: decisionStatus, headers: { "Content-Type": "application/problem+json" } },
        );
      }
      const body = (await request.json()) as Record<string, unknown>;
      run.decisions.push({ approvalId: params.approvalId, ...body });
      const approved = body.approved === true;
      run.journal.push(
        entry(4, "ApprovalDecided", {
          approvalId: APPROVAL_ID,
          status: approved ? "Approved" : "Rejected",
        }),
        entry(5, "StepCompleted", {
          stepId: STEP_ID(2),
          state: JSON.stringify({ analysis: approved ? "Found 3 claims." : "Skipped the search." }),
        }),
      );
      run.status = "Completed";
      return HttpResponse.json({ approvalId: APPROVAL_ID, status: "Approved" }, { status: 202 });
    }),
  );
  return run;
}

async function startRun(user: TestUser) {
  await screen.findByRole(
    "heading",
    { name: "AI Workspace", level: 1 },
    { timeout: FIRST_RENDER_TIMEOUT_MS },
  );
  await chooseWorkflow(user, "PRD to Backlog");
  const messageBox = screen.getByRole("textbox", { name: "Describe what you want to accomplish" });
  await user.click(messageBox);
  await user.paste("Analyze the brief");
  await user.click(screen.getByRole("button", { name: "Send" }));
}

async function findApprovalCard() {
  return screen.findByRole("article", { name: "PRD Analyst Agent" });
}

describe("a tool call waiting for approval", { timeout: 40_000 }, () => {
  it("shows the agent, the tool and its arguments, and continues the run once approved", async () => {
    const run = serveWaitingRun();
    const { user } = renderApp("/ai-workspace");
    await startRun(user);

    const card = await findApprovalCard();
    expect(within(card).getByText("Needs Approval")).toBeInTheDocument();
    expect(within(card).getByText(/PRD Analyst Agent wants to call rag_search/)).toBeVisible();
    expect(within(card).getByLabelText("Proposed arguments")).toHaveTextContent(
      /"query": "claims eligibility"/,
    );

    await user.click(within(card).getByRole("textbox", { name: "Comment" }));
    await user.paste("Looks fine");
    await user.click(within(card).getByRole("button", { name: "Approve" }));

    expect(run.decisions).toEqual([
      { approvalId: APPROVAL_ID, approved: true, approveAllForRun: false, comment: "Looks fine" },
    ]);
    expect(await screen.findByText("Approved rag_search. Looks fine")).toBeInTheDocument();
    // The run's reply (also previewed under its step) arrives with the next poll.
    expect(
      (await screen.findAllByText("Found 3 claims.", {}, { timeout: 8_000 })).length,
    ).toBeGreaterThan(0);
    expect(screen.queryByRole("article", { name: "PRD Analyst Agent" })).not.toBeInTheDocument();
  });

  it("sends a rejection with its reason", async () => {
    const run = serveWaitingRun();
    const { user } = renderApp("/ai-workspace");
    await startRun(user);

    const card = await findApprovalCard();
    await user.click(within(card).getByRole("textbox", { name: "Comment" }));
    await user.paste("Search the other project");
    await user.click(within(card).getByRole("button", { name: "Reject" }));

    expect(run.decisions).toEqual([
      {
        approvalId: APPROVAL_ID,
        approved: false,
        approveAllForRun: false,
        comment: "Search the other project",
      },
    ]);
    expect(
      await screen.findByText("Rejected rag_search. Search the other project"),
    ).toBeInTheDocument();
  });

  it("approves every tool call of the run at once, and says so", async () => {
    const run = serveWaitingRun();
    const { user } = renderApp("/ai-workspace");
    await startRun(user);

    const card = await findApprovalCard();
    const approveAll = within(card).getByRole("button", { name: "Approve all for this run" });
    expect(approveAll).toHaveAccessibleDescription(/every other tool call of this run/);
    await user.click(approveAll);

    expect(run.decisions).toEqual([
      { approvalId: APPROVAL_ID, approved: true, approveAllForRun: true, comment: null },
    ]);
    expect(
      await screen.findByText("Approved rag_search and all further tool calls for this run."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("article", { name: "PRD Analyst Agent" })).not.toBeInTheDocument();
  });

  it("explains a missing approval permission and keeps the request open", async () => {
    serveWaitingRun({ decisionStatus: 403 });
    const { user } = renderApp("/ai-workspace");
    await startRun(user);

    const card = await findApprovalCard();
    await user.click(within(card).getByRole("button", { name: "Approve" }));

    expect(await within(card).findByRole("alert")).toHaveTextContent(/run\.approve permission/);
    expect(within(card).getByRole("button", { name: "Approve" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "New chat" }));
  });
});

describe("with the run's live activity", { timeout: 40_000 }, () => {
  const AGENT = {
    stepId: STEP_ID(2),
    agentId: "agent-prd-analyst",
    agentName: "PRD Analyst Agent",
  };

  afterEach(() => registerRunEventSource(null));

  /** Streams the run's start and the agent at work, then waits for the run to end. */
  function streamAgentAtWork() {
    registerRunEventSource({
      follow: async (run, { onEvent }, _signal, finished) => {
        const send = (sequence: number, eventType: string, data: Record<string, unknown> = {}) => {
          const event = parseActivityEvent(
            JSON.stringify({
              eventId: `${run.runId}:${sequence}`,
              eventType,
              runId: run.runId,
              sequence,
              data,
            }),
          );
          if (event) onEvent(event);
        };
        send(1, "RunStarted");
        send(2, "StepStarted", AGENT);
        await finished;
      },
    });
  }

  async function findAgentInActivity() {
    const live = await screen.findByRole("region", { name: "Workflow activity" });
    const agent = (await within(live).findByText("PRD Analyst Agent")).closest("li");
    if (!agent) throw new Error("The agent isn't listed in the activity.");
    return agent;
  }

  /** Opens the activity kept with the run's result. */
  async function openRecord(user: TestUser) {
    const conversation = screen.getByRole("log", { name: "Conversation" });
    await user.click(
      await within(conversation).findByText("Show workflow activity", undefined, {
        timeout: 8_000,
      }),
    );
    return within(conversation).getByRole("region", { name: "Workflow activity" });
  }

  it("asks for the approval right under the agent that wants the tool, and keeps the decision with it", async () => {
    streamAgentAtWork();
    const run = serveWaitingRun();
    const { user } = renderApp("/ai-workspace");
    await startRun(user);

    const agent = await findAgentInActivity();
    const request = await within(agent).findByRole("region", {
      name: "PRD Analyst Agent: Needs Approval",
    });
    expect(within(request).getByLabelText("Proposed arguments")).toHaveTextContent(
      /claims eligibility/,
    );
    // Only under the agent: the conversation doesn't ask again.
    expect(screen.queryByRole("article", { name: "PRD Analyst Agent" })).not.toBeInTheDocument();

    await user.click(within(request).getByRole("textbox", { name: "Comment" }));
    await user.paste("Looks fine");
    await user.click(within(request).getByRole("button", { name: "Approve" }));

    expect(run.decisions).toEqual([
      { approvalId: APPROVAL_ID, approved: true, approveAllForRun: false, comment: "Looks fine" },
    ]);
    const record = await openRecord(user);
    const recordedAgent = within(record).getByText("PRD Analyst Agent").closest("li");
    if (!recordedAgent) throw new Error("The agent isn't listed in the record.");
    expect(within(recordedAgent).getByText("Approval:")).toBeVisible();
    expect(within(recordedAgent).getByText("Approved")).toBeVisible();
    expect(within(recordedAgent).getByText(/Looks fine/)).toBeVisible();
    // The decision is shown with its agent, not as a message of its own.
    expect(screen.queryByText("Approved rag_search. Looks fine")).not.toBeInTheDocument();
  });

  it("asks an agent's question in bold right under it, with its own answer box, and keeps the answer with it", async () => {
    streamAgentAtWork();
    const run = serveWaitingRun();
    run.status = "AwaitingInput";
    run.journal = [
      entry(1, "RunStarted"),
      entry(2, "StepCompleted", { stepId: STEP_ID(1) }),
      entry(3, "HumanInputRequested", {
        inputId: "input-1",
        agentId: "agent-prd-analyst",
        question: "Which region is the report for?",
        context: "The request doesn't say.",
      }),
    ];
    const answers: unknown[] = [];
    server.use(
      http.post(`${RUN_URL}/inputs/:inputId`, async ({ request }) => {
        answers.push(await request.json());
        run.journal.push(
          entry(4, "HumanInputProvided", { inputId: "input-1" }),
          entry(5, "StepCompleted", {
            stepId: STEP_ID(2),
            state: JSON.stringify({ analysis: "EMEA report." }),
          }),
        );
        run.status = "Completed";
        return HttpResponse.json({ inputId: "input-1", status: "Provided" });
      }),
    );
    const { user } = renderApp("/ai-workspace");
    await startRun(user);

    const agent = await findAgentInActivity();
    const request = await within(agent).findByRole("region", {
      name: "PRD Analyst Agent: Needs Input",
    });
    expect(within(request).getByText("Which region is the report for?").tagName).toBe("STRONG");
    expect(within(request).getByText("The request doesn't say.")).toBeVisible();

    await user.click(within(request).getByRole("textbox", { name: /Your response/ }));
    await user.paste("EMEA");
    await user.click(within(request).getByRole("button", { name: "Submit information" }));

    expect(answers).toEqual([{ selectedOptions: [], response: "EMEA" }]);
    const record = await openRecord(user);
    const recordedAgent = within(record).getByText("PRD Analyst Agent").closest("li");
    if (!recordedAgent) throw new Error("The agent isn't listed in the record.");
    expect(within(recordedAgent).getByText("Your answer:")).toBeVisible();
    expect(within(recordedAgent).getByText("EMEA")).toBeVisible();
  });

  /** A run waiting on a question that offers answers (as the backend sends them); returns what was posted. */
  function serveQuestionWithOptions(
    answerStatus = 202,
    selection: { allowMultiple: boolean; maxSelections: number } = {
      allowMultiple: false,
      maxSelections: 1,
    },
    options = ["EMEA", "APAC"],
  ) {
    const run = serveWaitingRun();
    run.status = "AwaitingInput";
    run.journal = [
      entry(1, "RunStarted"),
      entry(2, "StepCompleted", { stepId: STEP_ID(1) }),
      entry(3, "HumanInputRequested", {
        inputId: "input-1",
        agentId: "agent-prd-analyst",
        question: "Which region is the report for?",
        options: JSON.stringify(options),
        maxSelections: String(selection.maxSelections),
        allowMultiple: String(selection.allowMultiple),
      }),
    ];
    const answers: unknown[] = [];
    server.use(
      http.post(`${RUN_URL}/inputs/:inputId`, async ({ request }) => {
        answers.push(await request.json());
        // Answered meanwhile (e.g. in another tab): the journal has it, the run has moved on.
        run.journal.push(entry(4, "HumanInputProvided", { inputId: "input-1" }));
        run.status = "Completed";
        if (answerStatus >= 400) {
          return HttpResponse.json(
            { title: "The input is no longer pending.", status: answerStatus },
            { status: answerStatus, headers: { "Content-Type": "application/problem+json" } },
          );
        }
        return HttpResponse.json({ inputId: "input-1", status: "Provided" }, { status: 202 });
      }),
    );
    return answers;
  }

  it("offers the agent's options as radio buttons, and sends the choice apart from any text", async () => {
    streamAgentAtWork();
    const answers = serveQuestionWithOptions();
    const { user } = renderApp("/ai-workspace");
    await startRun(user);

    const request = await within(await findAgentInActivity()).findByRole("region", {
      name: "PRD Analyst Agent: Needs Input",
    });
    const choices = within(request).getByRole("group", { name: "Choose an answer" });
    expect(
      within(choices)
        .getAllByRole("radio")
        .map((radio) => radio.getAttribute("value")),
    ).toEqual(["EMEA", "APAC"]);
    await user.click(within(choices).getByRole("radio", { name: "APAC" }));
    // The text box stays free for more context; it doesn't change the choice.
    const details = within(request).getByRole("textbox", {
      name: "Add details or write your own answer",
    });
    expect(details).toHaveValue("");
    await user.type(details, "Start with India");
    expect(within(choices).getByRole("radio", { name: "APAC" })).toBeChecked();
    await user.click(within(request).getByRole("button", { name: "Submit information" }));

    expect(answers).toEqual([{ selectedOptions: ["APAC"], response: "Start with India" }]);
    const record = await openRecord(user);
    expect(within(record).getByText("APAC")).toBeVisible();
    expect(within(record).getByText("Start with India")).toBeVisible();
  });

  it("asks for a choice or an answer before submitting", async () => {
    streamAgentAtWork();
    const answers = serveQuestionWithOptions();
    const { user } = renderApp("/ai-workspace");
    await startRun(user);

    const request = await within(await findAgentInActivity()).findByRole("region", {
      name: "PRD Analyst Agent: Needs Input",
    });
    await user.click(within(request).getByRole("button", { name: "Submit information" }));

    expect(within(request).getByRole("alert")).toHaveTextContent(
      "Choose an option, write your answer or attach a document before submitting.",
    );
    expect(answers).toEqual([]);
  });

  it("offers checkboxes when several may be picked, up to the limit the agent set", async () => {
    streamAgentAtWork();
    const answers = serveQuestionWithOptions(202, { allowMultiple: true, maxSelections: 2 }, [
      "EMEA",
      "APAC",
      "Americas",
    ]);
    const { user } = renderApp("/ai-workspace");
    await startRun(user);

    const request = await within(await findAgentInActivity()).findByRole("region", {
      name: "PRD Analyst Agent: Needs Input",
    });
    const choices = within(request).getByRole("group", { name: "Choose up to 2" });
    await user.click(within(choices).getByRole("checkbox", { name: "Americas" }));
    await user.click(within(choices).getByRole("checkbox", { name: "EMEA" }));
    expect(within(choices).getByRole("checkbox", { name: "EMEA" })).toBeChecked();
    // The limit is reached: the rest can't be picked until one is cleared.
    expect(within(choices).getByRole("checkbox", { name: "APAC" })).toBeDisabled();
    await user.click(within(choices).getByRole("checkbox", { name: "Americas" }));
    expect(within(choices).getByRole("checkbox", { name: "APAC" })).toBeEnabled();
    await user.click(within(choices).getByRole("checkbox", { name: "APAC" }));

    await user.click(within(request).getByRole("button", { name: "Submit information" }));
    // Picks are sent in the order offered; no text is sent as null.
    expect(answers).toEqual([{ selectedOptions: ["EMEA", "APAC"], response: null }]);
  });

  it("closes a question that is no longer waiting, after reading the run again", async () => {
    streamAgentAtWork();
    serveQuestionWithOptions(409);
    const { user } = renderApp("/ai-workspace");
    await startRun(user);

    const request = await within(await findAgentInActivity()).findByRole("region", {
      name: "PRD Analyst Agent: Needs Input",
    });
    await user.click(within(request).getByRole("radio", { name: "EMEA" }));
    await user.click(within(request).getByRole("button", { name: "Submit information" }));

    expect(await screen.findByText(/no longer waiting for an answer/)).toBeInTheDocument();
    expect(
      screen.queryByRole("region", { name: "PRD Analyst Agent: Needs Input" }),
    ).not.toBeInTheDocument();
  });

  describe("documents attached to an answer", () => {
    afterEach(() => registerDocumentServices(null));

    function buildFile(name: string, type = "application/pdf"): File {
      return new File(["content"], name, { type });
    }

    /** Ingestion that records each upload and indexes every file at once. */
    function serveDocuments(ingest?: DocumentServices["ingestion"]["ingest"]) {
      const uploads: string[][] = [];
      registerDocumentServices({
        ingestion: {
          ingest:
            ingest ??
            (({ files }) => {
              uploads.push(files.map((file) => file.name));
              return Promise.resolve(
                files.map((file, index) => ({ id: `doc-${index}`, fileName: file.name })),
              );
            }),
        },
      });
      return uploads;
    }

    function attachTo(container: HTMLElement, ...files: File[]) {
      const fileInput = container.querySelector<HTMLInputElement>('input[type="file"]');
      if (!fileInput) throw new Error("The form has no file input.");
      fireEvent.change(fileInput, { target: { files } });
    }

    async function findQuestion() {
      return within(await findAgentInActivity()).findByRole("region", {
        name: "PRD Analyst Agent: Needs Input",
      });
    }

    it("indexes several documents first, then sends the answer listing them", async () => {
      streamAgentAtWork();
      const uploads = serveDocuments();
      const answers = serveQuestionWithOptions();
      const { user } = renderApp("/ai-workspace");
      await startRun(user);

      const request = await findQuestion();
      expect(within(request).getByRole("button", { name: "Attach documents" })).toBeEnabled();
      attachTo(request, buildFile("Spec.pdf"), buildFile("Notes.docx"));
      attachTo(request, buildFile("Rates.pdf"));
      const attached = within(request).getByRole("list", { name: "Attached documents" });
      expect(within(attached).getAllByRole("listitem")).toHaveLength(3);
      await user.click(within(request).getByRole("radio", { name: "APAC" }));
      await user.click(
        within(request).getByRole("textbox", { name: "Add details or write your own answer" }),
      );
      await user.paste("Start with India");
      await user.click(within(request).getByRole("button", { name: "Submit information" }));

      expect(uploads).toEqual([["Spec.pdf", "Notes.docx", "Rates.pdf"]]);
      expect(answers).toEqual([
        {
          selectedOptions: ["APAC"],
          response: [
            "Start with India",
            "",
            "Attached documents:",
            "- Spec.pdf (document_id: doc-0)",
            "- Notes.docx (document_id: doc-1)",
            "- Rates.pdf (document_id: doc-2)",
          ].join("\n"),
        },
      ]);
      const record = await openRecord(user);
      expect(within(record).getByText("Attached: Spec.pdf, Notes.docx, Rates.pdf")).toBeVisible();
      // The documents list goes to the agent; the record shows only what the person wrote.
      expect(within(record).getByText("Start with India")).toBeVisible();
    });

    it("takes documents alone as an answer, and refuses an empty one or a file it can't read", async () => {
      streamAgentAtWork();
      serveDocuments();
      const answers = serveQuestionWithOptions();
      const { user } = renderApp("/ai-workspace");
      await startRun(user);

      const request = await findQuestion();
      await user.click(within(request).getByRole("button", { name: "Submit information" }));
      expect(within(request).getByRole("alert")).toHaveTextContent(
        "Choose an option, write your answer or attach a document before submitting.",
      );
      attachTo(request, buildFile("notes.txt", "text/plain"));
      expect(within(request).getByRole("alert")).toHaveTextContent(
        "notes.txt isn't a supported file type.",
      );
      attachTo(request, ...["a", "b", "c", "d", "e", "f"].map((name) => buildFile(`${name}.pdf`)));
      expect(within(request).getByRole("alert")).toHaveTextContent("You can attach up to 5 files.");
      const attached = within(request).getByRole("list", { name: "Attached documents" });
      for (const name of ["b", "c", "d", "e"]) {
        await user.click(within(attached).getByRole("button", { name: `Remove ${name}.pdf` }));
      }
      await user.click(within(request).getByRole("button", { name: "Submit information" }));

      expect(answers).toEqual([
        {
          selectedOptions: [],
          response: "Attached documents:\n- a.pdf (document_id: doc-0)",
        },
      ]);
    });

    it("keeps the answer and its documents when they can't be processed, and sends nothing", async () => {
      streamAgentAtWork();
      serveDocuments(() => Promise.reject(new Error("extraction failed")));
      const answers = serveQuestionWithOptions();
      const { user } = renderApp("/ai-workspace");
      await startRun(user);

      const request = await findQuestion();
      attachTo(request, buildFile("Spec.pdf"));
      await user.click(within(request).getByRole("button", { name: "Submit information" }));

      expect(await within(request).findByRole("alert")).toHaveTextContent(
        /Your documents couldn't be processed/,
      );
      expect(answers).toEqual([]);
      expect(within(request).getByText("Spec.pdf")).toBeInTheDocument();
    });

    it("doesn't upload the documents again when the answer is retried", async () => {
      streamAgentAtWork();
      const uploads = serveDocuments();
      const answers = serveQuestionWithOptions();
      let isDown = true;
      server.use(
        http.post(`${RUN_URL}/inputs/:inputId`, () =>
          isDown ? HttpResponse.json({ title: "Unavailable" }, { status: 500 }) : undefined,
        ),
      );
      const { user } = renderApp("/ai-workspace");
      await startRun(user);

      const request = await findQuestion();
      attachTo(request, buildFile("Spec.pdf"));
      await user.click(within(request).getByRole("button", { name: "Submit information" }));
      expect(await within(request).findByRole("alert")).toBeInTheDocument();
      expect(answers).toEqual([]);

      isDown = false;
      await user.click(within(request).getByRole("button", { name: "Submit information" }));
      expect(answers).toEqual([
        { selectedOptions: [], response: "Attached documents:\n- Spec.pdf (document_id: doc-0)" },
      ]);
      expect(uploads).toEqual([["Spec.pdf"]]);
    });

    it("shows each document's progress and locks the message box while the answer is sent", async () => {
      streamAgentAtWork();
      let finish = () => undefined as void;
      serveDocuments(({ files }, _signal, onProgress) => {
        const [file] = files;
        onProgress?.({
          fileName: file.name,
          sizeBytes: 2048,
          phase: "processing",
          stages: [
            { name: "extract", state: "done" },
            { name: "chunk", state: "active" },
          ],
        });
        return new Promise((resolve) => {
          finish = () => resolve([{ id: "doc-0", fileName: file.name }]);
        });
      });
      const answers = serveQuestionWithOptions();
      const { user } = renderApp("/ai-workspace");
      await startRun(user);

      const request = await findQuestion();
      attachTo(request, buildFile("Spec.pdf"));
      await user.click(within(request).getByRole("button", { name: "Submit information" }));

      const progress = await within(request).findByRole("region", {
        name: "Preparing your document",
      });
      expect(within(progress).getByText("Spec.pdf")).toBeVisible();
      expect(within(progress).getByText("0 of 1 ready")).toBeVisible();
      expect(within(progress).getByText(/Your answer is sent once it is ready/)).toBeVisible();
      expect(within(request).getByText("Uploading your documents…")).toBeVisible();
      const messageBox = screen.getByRole("textbox", {
        name: "Describe what you want to accomplish",
      });
      expect(messageBox).toBeDisabled();
      expect(screen.getByRole("button", { name: "Attach files" })).toBeDisabled();
      expect(within(request).getByRole("textbox")).toBeDisabled();
      expect(answers).toEqual([]);

      finish();

      await vi.waitFor(() =>
        expect(answers).toEqual([
          { selectedOptions: [], response: "Attached documents:\n- Spec.pdf (document_id: doc-0)" },
        ]),
      );
      await vi.waitFor(() => expect(messageBox).toBeEnabled());
    });

    it("sends documents attached in the message box as the reply", async () => {
      streamAgentAtWork();
      const uploads = serveDocuments();
      const answers = serveQuestionWithOptions();
      const { user } = renderApp("/ai-workspace");
      await startRun(user);
      await findQuestion();

      const messageBox = screen.getByRole("textbox", {
        name: "Describe what you want to accomplish",
      });
      const composer = messageBox.closest("form");
      if (!composer) throw new Error("The message box has no form.");
      attachTo(composer, buildFile("Spec.pdf"));
      // No text: the documents are the reply.
      await user.click(within(composer).getByRole("button", { name: "Send" }));

      await vi.waitFor(() =>
        expect(answers).toEqual([
          {
            selectedOptions: [],
            response: "Attached documents:\n- Spec.pdf (document_id: doc-0)",
          },
        ]),
      );
      expect(uploads).toEqual([["Spec.pdf"]]);
      await vi.waitFor(() =>
        expect(within(composer).queryByText("Spec.pdf")).not.toBeInTheDocument(),
      );
    });
  });
});
