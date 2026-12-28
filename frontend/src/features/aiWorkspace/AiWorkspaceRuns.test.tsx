import { fireEvent, screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import { personaAllowing, setMockPersona } from "../../test/mocks/authzMocks";
import { server } from "../../test/server";
import { chooseWorkflow } from "../../test/chooseWorkflow";
import type { DocumentServices } from "./documents/documentPipeline";
import { registerDocumentServices } from "./documents/documentServices";
import { INSTRUCTION_REQUIRED_ERROR } from "./hooks/useChatComposer";
import { parseActivityEvent } from "./liveActivity/runActivity";
import { registerRunEventSource } from "./liveActivity/runEventSource";

// Interrupted runs, generated files and documents, end to end through the workspace. The basic
// send flow is covered in AiWorkspace.test.tsx.

const PROJECT_ID = "project-healthcare-claims";
const PRD_WORKFLOW_NAME = "PRD to Backlog";
const RUNS_URL = "*/projects/:projectId/runs";
const WORKING_TEXT = "Running your workflow…";

afterEach(() => {
  vi.restoreAllMocks();
});

type TestUser = ReturnType<typeof renderApp>["user"];

async function renderWorkspace() {
  const rendered = renderApp("/ai-workspace");
  await screen.findByRole(
    "heading",
    { name: "AI Workspace", level: 1 },
    { timeout: FIRST_RENDER_TIMEOUT_MS },
  );
  await screen.findByText(/What would you like to work on in Healthcare Claims Platform\?/);
  return rendered;
}

function getMessageBox() {
  return screen.getByRole("textbox", { name: "Describe what you want to accomplish" });
}

function getConversation() {
  return screen.getByRole("log", { name: "Conversation" });
}

function buildFile(name: string, type = "application/pdf"): File {
  return new File(["content"], name, { type });
}

function attachFiles(...files: File[]) {
  const fileInput = document.querySelector<HTMLInputElement>('input[type="file"]');
  if (!fileInput) throw new Error("File input not found");
  fireEvent.change(fileInput, { target: { files } });
}

async function sendMessage(user: TestUser, message: string) {
  await user.click(getMessageBox());
  await user.clear(getMessageBox());
  await user.paste(message);
  await user.click(screen.getByRole("button", { name: "Send" }));
}

/** Records every run the workspace starts, then lets the mock API answer as usual. */
function recordStartedRuns(): string[] {
  const startedRuns: string[] = [];
  server.use(
    http.post(RUNS_URL, async ({ request }) => {
      const body = (await request.clone().json()) as { instruction: string };
      startedRuns.push(body.instruction);
    }),
  );
  return startedRuns;
}

function stateJournal(answer: string) {
  return [{ sequence: 5, type: "StepCompleted", data: { state: JSON.stringify({ answer }) } }];
}

// ---------- Interrupted runs ----------

const INTERRUPTED_RUN_ID = "22222222-2222-4222-8222-222222222222";

/** What the backend says about resuming a run (`RunResponse.canResume` and `resumeReason`). */
interface ResumeState {
  canResume: boolean;
  resumeReason?: string;
}

/** A stopped run can be resumed unless the test says otherwise. */
function interruptedSnapshot(
  status: string,
  resumeState: ResumeState = { canResume: status === "Interrupted" || status === "Failed" },
) {
  return {
    id: INTERRUPTED_RUN_ID,
    projectId: PROJECT_ID,
    workflowId: "w",
    status,
    currentStep: "review",
    ...resumeState,
  };
}

/** Serves a run that starts out interrupted (or `initialStatus`), so it can be resumed. */
function serveInterruptedRun({
  resume,
  initialStatus = "Interrupted",
  initialResumeState,
  resumeStateAfterRefusal,
  statusAfterResume = "Completed",
  journal = [],
}: {
  resume: () => Response;
  initialStatus?: string;
  /** What the backend says about the stopped run; resumable by default. */
  initialResumeState?: ResumeState;
  /** What the run reports once a resume request was refused (e.g. its configuration changed). */
  resumeStateAfterRefusal?: ResumeState;
  statusAfterResume?: string;
  journal?: unknown[];
}) {
  const resumeRequests: string[] = [];
  const startRequests: string[] = [];
  let resumed = false;
  let refused = false;
  server.use(
    http.post(RUNS_URL, () => {
      startRequests.push("start");
      return HttpResponse.json(interruptedSnapshot(initialStatus, initialResumeState), {
        status: 202,
      });
    }),
    http.post(`${RUNS_URL}/${INTERRUPTED_RUN_ID}/resume`, () => {
      resumeRequests.push(INTERRUPTED_RUN_ID);
      const response = resume();
      if (response.ok) resumed = true;
      else refused = true;
      return response;
    }),
    http.get(`${RUNS_URL}/${INTERRUPTED_RUN_ID}`, () =>
      HttpResponse.json(
        resumed
          ? interruptedSnapshot(statusAfterResume)
          : interruptedSnapshot(
              initialStatus,
              refused ? resumeStateAfterRefusal : initialResumeState,
            ),
      ),
    ),
    http.get(`${RUNS_URL}/${INTERRUPTED_RUN_ID}/journal`, () => HttpResponse.json(journal)),
    http.get(`${RUNS_URL}/${INTERRUPTED_RUN_ID}/artifacts`, () => HttpResponse.json([])),
  );
  return { resumeRequests, startRequests };
}

describe("interrupted runs", () => {
  it("explains where the run stopped and offers Resume instead of a new run", async () => {
    serveInterruptedRun({
      resume: () => HttpResponse.json({}),
      journal: [
        {
          sequence: 2,
          type: "StepCompleted",
          data: { state: JSON.stringify({ draft: "Half done" }) },
        },
      ],
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);

    await sendMessage(user, "Go");

    const conversation = within(getConversation());
    expect(
      await conversation.findByText(/The workflow was interrupted at step "review"/),
    ).toBeInTheDocument();
    expect(conversation.getByText(/Half done/)).toBeInTheDocument();
    expect(conversation.getByRole("button", { name: "Resume" })).toBeEnabled();
    expect(conversation.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
    expect(conversation.queryByText(WORKING_TEXT)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
  });

  it("resumes the same run and shows its result", async () => {
    const { resumeRequests, startRequests } = serveInterruptedRun({
      resume: () => HttpResponse.json(interruptedSnapshot("Completed")),
      journal: stateJournal("Finished after resuming."),
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");

    await user.click(await within(getConversation()).findByRole("button", { name: "Resume" }));

    expect(
      await within(getConversation()).findByText("Finished after resuming."),
    ).toBeInTheDocument();
    expect(resumeRequests).toEqual([INTERRUPTED_RUN_ID]);
    expect(startRequests).toHaveLength(1);
    // The resumed run can no longer be resumed from the message that offered it.
    expect(
      within(getConversation()).queryByRole("button", { name: "Resume" }),
    ).not.toBeInTheDocument();
  });

  it("keeps waiting on the resumed run until it reaches a terminal status", async () => {
    serveInterruptedRun({
      resume: () => HttpResponse.json(interruptedSnapshot("Running")),
      journal: stateJournal("Finished after resuming."),
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");

    await user.click(await within(getConversation()).findByRole("button", { name: "Resume" }));

    expect(within(getConversation()).getByText(WORKING_TEXT)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    expect(
      await within(getConversation()).findByText("Finished after resuming.", {}, { timeout: 6000 }),
    ).toBeInTheDocument();
    expect(within(getConversation()).queryByText(WORKING_TEXT)).not.toBeInTheDocument();
  });

  it("reports a resume that failed for no known reason in general words, and offers Resume again", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveInterruptedRun({
      resume: () =>
        HttpResponse.json(
          { title: "Conflict", detail: "Raw backend wording that people should not see." },
          { status: 409, headers: { "Content-Type": "application/problem+json" } },
        ),
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");

    await user.click(await within(getConversation()).findByRole("button", { name: "Resume" }));

    expect(
      await within(getConversation()).findByText("The run could not be resumed. Please try again."),
    ).toBeInTheDocument();
    expect(within(getConversation()).queryByText(/Raw backend wording/)).not.toBeInTheDocument();
    expect(within(getConversation()).getByRole("button", { name: "Resume" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
  });
});

describe("a failed run the backend can resume", () => {
  const FAILED_JOURNAL = [
    {
      sequence: 2,
      type: "StepCompleted",
      data: { stepId: "draft", state: JSON.stringify({ draft: "Draft kept" }) },
    },
    { sequence: 3, type: "RunFailed", data: { code: "agent.timeout", stepId: "review" } },
  ];

  it("offers Resume next to Try again, whatever the failure was", async () => {
    serveInterruptedRun({
      resume: () => HttpResponse.json({}),
      initialStatus: "Failed",
      journal: FAILED_JOURNAL,
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);

    await sendMessage(user, "Go");

    const conversation = within(getConversation());
    expect(
      await conversation.findByText(/The workflow failed \(agent\.timeout\)/),
    ).toBeInTheDocument();
    expect(conversation.getByText(/Draft kept/)).toBeInTheDocument();
    expect(conversation.getByRole("button", { name: "Resume" })).toBeEnabled();
    expect(conversation.getByRole("button", { name: "Try again" })).toBeEnabled();
  });

  it("starts a new run with Try again, and resumes nothing", async () => {
    const { resumeRequests, startRequests } = serveInterruptedRun({
      resume: () => HttpResponse.json({}),
      initialStatus: "Failed",
      journal: FAILED_JOURNAL,
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");

    await user.click(await within(getConversation()).findByRole("button", { name: "Try again" }));

    await vi.waitFor(() => expect(startRequests).toHaveLength(2));
    expect(resumeRequests).toHaveLength(0);
  });

  it("continues the same run with Resume, and starts nothing", async () => {
    const { resumeRequests, startRequests } = serveInterruptedRun({
      resume: () => HttpResponse.json(interruptedSnapshot("Completed")),
      initialStatus: "Failed",
      journal: [...FAILED_JOURNAL, ...stateJournal("Finished after resuming.")],
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");

    await user.click(await within(getConversation()).findByRole("button", { name: "Resume" }));

    expect(
      await within(getConversation()).findByText("Finished after resuming."),
    ).toBeInTheDocument();
    expect(resumeRequests).toEqual([INTERRUPTED_RUN_ID]);
    expect(startRequests).toHaveLength(1);
    // The run went through, so the failure above it no longer offers Resume or Try again.
    expect(
      within(getConversation()).queryByRole("button", { name: "Resume" }),
    ).not.toBeInTheDocument();
    expect(
      within(getConversation()).queryByRole("button", { name: "Try again" }),
    ).not.toBeInTheDocument();
  });

  it("offers Resume and Try again once, on the latest message, when the resumed run fails again", async () => {
    const { resumeRequests } = serveInterruptedRun({
      resume: () => HttpResponse.json(interruptedSnapshot("Failed")),
      initialStatus: "Failed",
      journal: FAILED_JOURNAL,
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");

    await user.click(await within(getConversation()).findByRole("button", { name: "Resume" }));

    await vi.waitFor(() => expect(resumeRequests).toHaveLength(1));
    const conversation = within(getConversation());
    await vi.waitFor(() =>
      expect(conversation.getAllByRole("button", { name: "Resume" })).toHaveLength(1),
    );
    expect(conversation.getAllByRole("button", { name: "Try again" })).toHaveLength(1);
  });

  it("says why, in words, when the backend says it can't be resumed, and offers only Try again", async () => {
    const { resumeRequests } = serveInterruptedRun({
      resume: () => HttpResponse.json({}),
      initialStatus: "Failed",
      initialResumeState: { canResume: false, resumeReason: "run.configuration_changed" },
      journal: FAILED_JOURNAL,
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);

    await sendMessage(user, "Go");

    const conversation = within(getConversation());
    expect(
      await conversation.findByText(
        /It can't be resumed: The project's configuration changed after this run started\./,
      ),
    ).toBeInTheDocument();
    expect(conversation.queryByText(/run\.configuration_changed/)).not.toBeInTheDocument();
    expect(conversation.queryByRole("button", { name: "Resume" })).not.toBeInTheDocument();
    expect(conversation.getByRole("button", { name: "Try again" })).toBeEnabled();
    expect(resumeRequests).toHaveLength(0);
  });

  it("explains a resume the backend refuses when it is asked, and stops offering Resume", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { startRequests } = serveInterruptedRun({
      resume: () =>
        HttpResponse.json(
          {
            title: "Platform request rejected",
            detail: "Run cannot be resumed (run.side_effect_indeterminate).",
            code: "run.not_resumable",
          },
          { status: 409, headers: { "Content-Type": "application/problem+json" } },
        ),
      initialStatus: "Failed",
      resumeStateAfterRefusal: { canResume: false, resumeReason: "run.side_effect_indeterminate" },
      journal: FAILED_JOURNAL,
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");

    await user.click(await within(getConversation()).findByRole("button", { name: "Resume" }));

    const conversation = within(getConversation());
    expect(
      await conversation.findByText(
        "It can't be resumed: The step that stopped had already used a tool, so running it again could repeat what it did.",
      ),
    ).toBeInTheDocument();
    expect(conversation.queryByText(/run\.side_effect_indeterminate/)).not.toBeInTheDocument();
    expect(conversation.queryByRole("button", { name: "Resume" })).not.toBeInTheDocument();
    expect(conversation.getByRole("button", { name: "Try again" })).toBeEnabled();
    expect(startRequests).toHaveLength(1);
  });

  it("follows a run somebody else resumed first, instead of reporting an error", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { resumeRequests, startRequests } = serveInterruptedRun({
      resume: () =>
        HttpResponse.json(
          {
            title: "Platform request rejected",
            detail: "Already executing.",
            code: "run.already_running",
          },
          { status: 409, headers: { "Content-Type": "application/problem+json" } },
        ),
      initialStatus: "Failed",
      journal: FAILED_JOURNAL,
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");
    const resume = await within(getConversation()).findByRole("button", { name: "Resume" });
    // Meanwhile the run was resumed elsewhere and finished.
    server.use(
      http.get(`${RUNS_URL}/${INTERRUPTED_RUN_ID}`, () =>
        HttpResponse.json(interruptedSnapshot("Completed")),
      ),
      http.get(`${RUNS_URL}/${INTERRUPTED_RUN_ID}/journal`, () =>
        HttpResponse.json(stateJournal("Finished by someone else.")),
      ),
    );

    await user.click(resume);

    expect(
      await within(getConversation()).findByText(
        "Finished by someone else.",
        {},
        { timeout: 6000 },
      ),
    ).toBeInTheDocument();
    expect(
      within(getConversation()).queryByText("This run is already running."),
    ).not.toBeInTheDocument();
    expect(resumeRequests).toHaveLength(1);
    expect(startRequests).toHaveLength(1);
  });

  it("explains a missing permission when the backend refuses, and keeps Resume for someone who has it", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveInterruptedRun({
      resume: () =>
        HttpResponse.json(
          { title: "Forbidden", detail: "Missing run.resume.", code: "auth.forbidden" },
          { status: 403, headers: { "Content-Type": "application/problem+json" } },
        ),
      initialStatus: "Failed",
      journal: FAILED_JOURNAL,
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");

    await user.click(await within(getConversation()).findByRole("button", { name: "Resume" }));

    expect(
      await within(getConversation()).findByText(/You don't have permission to resume runs/),
    ).toBeInTheDocument();
    expect(within(getConversation()).getByRole("button", { name: "Resume" })).toBeEnabled();
  });

  it("offers Resume to anyone who may run, with no separate resume permission", async () => {
    setMockPersona(personaAllowing(["run.start"]));
    const { resumeRequests } = serveInterruptedRun({
      resume: () => HttpResponse.json({ id: "run-1", status: "Pending" }, { status: 202 }),
      initialStatus: "Failed",
      journal: FAILED_JOURNAL,
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");

    const resume = await within(getConversation()).findByRole("button", { name: "Resume" });

    expect(resume).toBeEnabled();
    expect(resume).not.toHaveAttribute("title", "You don't have permission to do this.");
    await user.click(resume);
    await vi.waitFor(() => expect(resumeRequests).toHaveLength(1));
  });

  // Without `run.start` the AI Workspace is not open to the person at all (the route is guarded),
  // so the chat has no "Resume disabled" state to show; the History list has one (HistoryResume).
});

describe("runs a model provider error stopped", () => {
  const PROVIDER_JOURNAL = [
    {
      sequence: 2,
      type: "StepCompleted",
      data: { stepId: "draft", state: JSON.stringify({ draft: "Draft kept" }) },
    },
    { sequence: 3, type: "StepFailed", data: { stepId: "review", code: "provider.http.504" } },
    { sequence: 4, type: "RunFailed", data: { code: "provider.http.504" } },
  ];

  function serveProviderFailure(resume: () => Response) {
    return serveInterruptedRun({ resume, initialStatus: "Failed", journal: PROVIDER_JOURNAL });
  }

  it("says the provider timed out, keeps the completed work and offers Resume, not a new run", async () => {
    serveProviderFailure(() => HttpResponse.json({}));
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");

    const conversation = within(getConversation());
    expect(
      await conversation.findByText(
        /The model provider timed out during review\. Your completed work is saved\./,
      ),
    ).toBeInTheDocument();
    expect(conversation.getByText(/Draft kept/)).toBeInTheDocument();
    expect(conversation.getByRole("button", { name: "Resume" })).toBeEnabled();
    // A new run stays possible, by the person's choice.
    expect(conversation.getByRole("button", { name: "Try again" })).toBeEnabled();
  });

  it("resumes the same run once, and follows it to its result", async () => {
    const { resumeRequests, startRequests } = serveProviderFailure(
      () => new HttpResponse(null, { status: 202 }),
    );
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");

    const resume = await within(getConversation()).findByRole("button", { name: "Resume" });
    await user.dblClick(resume);

    expect(within(getConversation()).getByText(WORKING_TEXT)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    await vi.waitFor(
      () => expect(within(getConversation()).queryByText(WORKING_TEXT)).not.toBeInTheDocument(),
      { timeout: 6000 },
    );
    expect(resumeRequests).toEqual([INTERRUPTED_RUN_ID]);
    expect(startRequests).toHaveLength(1);
  });

  it("reads the run again on coming back, and follows it instead of offering Resume once it has moved on", async () => {
    const { resumeRequests } = serveProviderFailure(() => HttpResponse.json({}));
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");
    await within(getConversation()).findByRole("button", { name: "Resume" });

    // Meanwhile the run was resumed elsewhere and finished.
    const runReads: string[] = [];
    server.use(
      http.get(`${RUNS_URL}/${INTERRUPTED_RUN_ID}`, () => {
        runReads.push("read");
        return HttpResponse.json(interruptedSnapshot("Completed"));
      }),
      http.get(`${RUNS_URL}/${INTERRUPTED_RUN_ID}/journal`, () =>
        HttpResponse.json(stateJournal("Finished elsewhere.")),
      ),
    );
    const navigation = screen.getByRole("navigation", { name: "Main" });
    await user.click(within(navigation).getByRole("link", { name: "LLM Configuration" }));
    // The workspace has really been left (a lazy page keeps the previous one on screen while it loads).
    await screen.findByRole(
      "heading",
      { name: "LLM Configuration", level: 1 },
      { timeout: FIRST_RENDER_TIMEOUT_MS },
    );
    expect(screen.queryByRole("log", { name: "Conversation" })).not.toBeInTheDocument();
    await user.click(within(navigation).getByRole("link", { name: "AI Workspace" }));
    await screen.findByRole(
      "heading",
      { name: "AI Workspace", level: 1 },
      { timeout: FIRST_RENDER_TIMEOUT_MS },
    );

    expect(
      await within(getConversation()).findByText("Finished elsewhere.", {}, { timeout: 6000 }),
    ).toBeInTheDocument();
    expect(runReads.length).toBeGreaterThan(0);
    expect(resumeRequests).toHaveLength(0);
    expect(
      within(getConversation()).queryByRole("button", { name: "Resume" }),
    ).not.toBeInTheDocument();
  });

  it("keeps the completed work and offers Resume again when the resume request is lost in transit", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { startRequests } = serveProviderFailure(() => HttpResponse.error());
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Go");

    await user.click(await within(getConversation()).findByRole("button", { name: "Resume" }));

    const conversation = within(getConversation());
    expect(await conversation.findByText(/couldn't reach the server/)).toBeInTheDocument();
    expect(conversation.getByRole("button", { name: "Resume" })).toBeEnabled();
    expect(conversation.getByText(/Draft kept/)).toBeInTheDocument();
    expect(startRequests).toHaveLength(1);
  });
});

// ---------- Generated files ----------

describe("generated files", () => {
  const ARTIFACT_ID = "33333333-3333-4333-8333-333333333333";
  const PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation";
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;

  beforeEach(() => {
    Object.assign(URL, {
      createObjectURL: () => "blob:generated",
      revokeObjectURL: () => undefined,
    });
  });

  afterEach(() => {
    Object.assign(URL, {
      createObjectURL: originalCreateObjectURL,
      revokeObjectURL: originalRevokeObjectURL,
    });
  });

  function serveRunWithDeck(content: () => Response) {
    const runId = "44444444-4444-4444-8444-444444444444";
    const run = { id: runId, projectId: PROJECT_ID, workflowId: "w", status: "Completed" };
    server.use(
      http.post(RUNS_URL, () => HttpResponse.json(run, { status: 202 })),
      http.get(`${RUNS_URL}/${runId}/journal`, () =>
        HttpResponse.json(stateJournal("The deck is ready.")),
      ),
      http.get(`${RUNS_URL}/${runId}/artifacts`, () =>
        HttpResponse.json([
          { id: "upload", key: "uploads/000-brief.txt", contentType: "text/plain", sizeBytes: 3 },
          {
            id: ARTIFACT_ID,
            key: "generated/overview.pptx",
            kind: "File",
            contentType: PPTX,
            sizeBytes: 2048,
            partial: false,
          },
        ]),
      ),
      http.get(`${RUNS_URL}/${runId}/artifacts/${ARTIFACT_ID}/content`, content),
    );
  }

  it("shows the workflow's answer with a download for each generated file, not for what was sent in", async () => {
    serveRunWithDeck(() => new HttpResponse(new Uint8Array([1, 2, 3])));
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);

    await sendMessage(user, "Make slides");

    expect(await within(getConversation()).findByText("The deck is ready.")).toBeInTheDocument();
    const files = within(within(getConversation()).getByRole("list", { name: "Generated files" }));
    expect(files.getAllByRole("button")).toHaveLength(1);
    expect(files.getByRole("button", { name: "Download overview.pptx" })).toBeEnabled();
  });

  it("downloads a generated file under its own name", async () => {
    serveRunWithDeck(
      () => new HttpResponse(new Uint8Array([1, 2, 3]), { headers: { "Content-Type": PPTX } }),
    );
    const savedAs: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      savedAs.push(this.download);
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Make slides");

    await user.click(
      await within(getConversation()).findByRole("button", { name: "Download overview.pptx" }),
    );

    await vi.waitFor(() => expect(savedAs).toEqual(["overview.pptx"]));
  });

  it("tells the user when a file cannot be downloaded", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveRunWithDeck(() => new HttpResponse(null, { status: 404 }));
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Make slides");

    await user.click(
      await within(getConversation()).findByRole("button", { name: "Download overview.pptx" }),
    );

    expect(await screen.findByText(/overview\.pptx couldn't be downloaded/)).toBeInTheDocument();
  });
});

// ---------- Documents ----------

describe("documents: ingested first, then read by the agent", () => {
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;

  beforeEach(() => {
    Object.assign(URL, {
      createObjectURL: (file: File) => `blob:${file.name}`,
      revokeObjectURL: () => undefined,
    });
  });

  afterEach(() => {
    registerDocumentServices(null);
    Object.assign(URL, {
      createObjectURL: originalCreateObjectURL,
      revokeObjectURL: originalRevokeObjectURL,
    });
  });

  /** Records each start-run request: its instruction and whether any file went with it. */
  function recordRunRequests() {
    const runRequests: { instruction: string; fileCount: number }[] = [];
    server.use(
      http.post(RUNS_URL, async ({ request }) => {
        const body = (await request.clone().json()) as { instruction: string };
        runRequests.push({
          instruction: body.instruction,
          fileCount: 0,
        });
      }),
    );
    return runRequests;
  }

  /** Ingestion that finishes only when the test says so, so the waiting state can be seen. */
  function buildServices(ingest?: DocumentServices["ingestion"]["ingest"]): {
    services: DocumentServices;
    ingested: string[][];
    finish: () => void;
  } {
    const ingested: string[][] = [];
    let finish = () => undefined as void;
    const services: DocumentServices = {
      ingestion: {
        ingest:
          ingest ??
          (({ files }) => {
            ingested.push(files.map((file) => file.name));
            return new Promise((resolve) => {
              finish = () =>
                resolve(files.map((file, index) => ({ id: `doc-${index}`, fileName: file.name })));
            });
          }),
      },
    };
    return { services, ingested, finish: () => finish() };
  }

  it("processes the documents before the run, then runs with their ids and no files", async () => {
    const { services, ingested, finish } = buildServices();
    registerDocumentServices(services);
    const runRequests = recordRunRequests();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    attachFiles(buildFile("PRD_Claims.pdf"));

    await sendMessage(user, "Summarise the triage rules");

    expect(await within(getConversation()).findByText("Processing your documents…")).toBeVisible();
    expect(ingested).toEqual([["PRD_Claims.pdf"]]);
    expect(runRequests).toEqual([]);

    finish();

    await within(getConversation()).findByText(/^Mock API response to: Summarise the triage rules/);
    expect(runRequests).toHaveLength(1);
    expect(runRequests[0].fileCount).toBe(0);
    expect(runRequests[0].instruction).toBe(
      [
        "Summarise the triage rules",
        "",
        "Attached documents:",
        "- PRD_Claims.pdf (document_id: doc-0)",
      ].join("\n"),
    );
  });

  it("shows each document's progress, stage by stage, while it is prepared", async () => {
    let finish = () => undefined as void;
    const { services } = buildServices(({ files }, _signal, onProgress) => {
      const [file] = files;
      onProgress?.({ fileName: file.name, sizeBytes: 2048, phase: "uploading", stages: [] });
      onProgress?.({
        fileName: file.name,
        sizeBytes: 2048,
        phase: "processing",
        stages: [
          { name: "extract", state: "done" },
          { name: "chunk", state: "active" },
          { name: "embed", state: "waiting" },
        ],
      });
      return new Promise((resolve) => {
        finish = () => resolve([{ id: "doc-0", fileName: file.name }]);
      });
    });
    registerDocumentServices(services);
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    attachFiles(buildFile("PRD_Claims.pdf"));

    await sendMessage(user, "Summarise the triage rules");

    const card = await within(getConversation()).findByRole("region", {
      name: "Preparing your document",
    });
    expect(within(card).getByText("0 of 1 ready")).toBeVisible();
    expect(within(card).getByText("PRD_Claims.pdf")).toBeVisible();
    expect(within(card).getByText("2 KB")).toBeVisible();
    expect(within(card).getByText("Processing")).toBeVisible();
    expect(within(card).getByText("Chunk…")).toBeVisible();
    expect(within(card).getByRole("progressbar", { name: "PRD_Claims.pdf progress" })).toHaveValue(
      40,
    );
    const steps = within(card).getByRole("list", { name: "Steps for PRD_Claims.pdf" });
    expect(
      within(steps)
        .getAllByRole("listitem")
        .map((step) => step.textContent),
    ).toEqual([
      "Upload: done",
      "Extract: done",
      "Chunk: in progress",
      "Embed: to do",
      "Ready: to do",
    ]);
    expect(screen.queryByText("Processing your documents…")).not.toBeInTheDocument();

    finish();

    await within(getConversation()).findByText(/^Mock API response to: Summarise the triage rules/);
    expect(
      screen.queryByRole("region", { name: "Preparing your document" }),
    ).not.toBeInTheDocument();
  });

  it("runs a follow-up through the workflow with the documents attached earlier, without uploading them again", async () => {
    const { services, ingested, finish } = buildServices();
    registerDocumentServices(services);
    const runRequests = recordRunRequests();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    attachFiles(buildFile("PRD_Claims.pdf"));
    await sendMessage(user, "Summarise the triage rules");
    await within(getConversation()).findByText("Processing your documents…");
    finish();
    await within(getConversation()).findByText(/^Mock API response to: Summarise the triage rules/);

    await sendMessage(user, "What are the deadlines?");

    await within(getConversation()).findByText(/^Mock API response to: What are the deadlines\?/);
    expect(ingested).toEqual([["PRD_Claims.pdf"]]);
    expect(runRequests).toHaveLength(2);
    expect(runRequests[1].instruction).toMatch(/^What are the deadlines\?\n/);
    expect(runRequests[1].instruction).toContain("- PRD_Claims.pdf (document_id: doc-0)");
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
  });

  it("runs the workflow again when a follow-up attaches new documents", async () => {
    const { services, finish } = buildServices();
    registerDocumentServices(services);
    const runRequests = recordRunRequests();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    attachFiles(buildFile("PRD_Claims.pdf"));
    await sendMessage(user, "Summarise the triage rules");
    await within(getConversation()).findByText("Processing your documents…");
    finish();
    await within(getConversation()).findByText(/^Mock API response to: Summarise the triage rules/);

    attachFiles(buildFile("Spec.docx"));
    await sendMessage(user, "Compare with the spec");
    await within(getConversation()).findByText("Processing your documents…");
    finish();

    await within(getConversation()).findByText(/^Mock API response to: Compare with the spec/);
    expect(runRequests).toHaveLength(2);
    expect(runRequests[1].instruction).toContain("- Spec.docx (document_id: doc-0)");
  });

  it("does not start the workflow when ingestion fails, and says why", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { services } = buildServices(() => Promise.reject(new Error("extraction failed")));
    registerDocumentServices(services);
    const startedRuns = recordStartedRuns();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    attachFiles(buildFile("PRD_Claims.pdf"));

    await sendMessage(user, "Summarise the triage rules");

    expect(
      await within(getConversation()).findByText(/Your documents couldn't be processed/),
    ).toBeInTheDocument();
    expect(startedRuns).toEqual([]);
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
  });

  it("asks what to do with the documents when the message has no instruction", async () => {
    registerDocumentServices(buildServices().services);
    const startedRuns = recordStartedRuns();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    attachFiles(buildFile("PRD_Claims.pdf"));
    await user.click(getMessageBox());
    await user.clear(getMessageBox());

    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(screen.getByRole("alert")).toHaveTextContent(INSTRUCTION_REQUIRED_ERROR);
    expect(startedRuns).toEqual([]);
  });

  it("still sends a prompt-only message without touching the document services", async () => {
    const { services, ingested } = buildServices();
    registerDocumentServices(services);
    const startedRuns = recordStartedRuns();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);

    await sendMessage(user, "No documents here");

    await within(getConversation()).findByText("Mock API response to: No documents here");
    expect(ingested).toEqual([]);
    expect(startedRuns).toHaveLength(1);
    expect(screen.queryByText("Processing your documents…")).not.toBeInTheDocument();
  });
});

// ---------- Live activity ----------

describe("live activity while the workflow runs", () => {
  const LIVE_RUN_ID = "33333333-3333-4333-8333-333333333333";
  const AGENT = { stepId: "step-1", agentId: "agent-prd-analyst", agentName: "PRD Analyst Agent" };

  afterEach(() => {
    registerRunEventSource(null);
  });

  function activityEvent(sequence: number, eventType: string, data: Record<string, unknown> = {}) {
    const event = parseActivityEvent(
      JSON.stringify({
        eventId: `${LIVE_RUN_ID}:${sequence}`,
        eventType,
        runId: LIVE_RUN_ID,
        sequence,
        data,
      }),
    );
    if (!event) throw new Error("not an event");
    return event;
  }

  /** A run that keeps running until `finishRun` is called, then completes with an answer. */
  function serveLongRun() {
    let finished = false;
    const snapshot = () => ({
      id: LIVE_RUN_ID,
      projectId: PROJECT_ID,
      workflowId: "w",
      status: finished ? "Completed" : "Running",
      currentStep: "step-1",
    });
    server.use(
      http.post(RUNS_URL, () => HttpResponse.json(snapshot(), { status: 202 })),
      http.get(`${RUNS_URL}/${LIVE_RUN_ID}`, () => HttpResponse.json(snapshot())),
      http.get(`${RUNS_URL}/${LIVE_RUN_ID}/journal`, () =>
        HttpResponse.json(stateJournal("The final answer")),
      ),
      http.get(`${RUNS_URL}/${LIVE_RUN_ID}/artifacts`, () => HttpResponse.json([])),
    );
    return {
      finishRun: () => {
        finished = true;
      },
    };
  }

  it("shows each agent's status, skills and tool calls live, then keeps them with the result", async () => {
    const { finishRun } = serveLongRun();
    const followed: string[] = [];
    registerRunEventSource({
      follow: async (run, { onEvent }, _signal, finishedRun) => {
        followed.push(run.runId);
        onEvent(activityEvent(1, "RunStarted"));
        onEvent(activityEvent(2, "StepStarted", AGENT));
        onEvent(activityEvent(3, "ToolCallStarted", { ...AGENT, toolName: "rag_search" }));
        await finishedRun;
        onEvent(activityEvent(4, "ToolCallCompleted", { ...AGENT, toolName: "rag_search" }));
        onEvent(
          activityEvent(5, "StepCompleted", {
            ...AGENT,
            state: JSON.stringify({ output: "Requirements found" }),
          }),
        );
        onEvent(activityEvent(6, "RunCompleted"));
      },
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);

    await sendMessage(user, "Analyse the PRD");

    const live = await screen.findByRole("region", { name: "Workflow activity" });
    expect(within(live).getByText("Live activity")).toBeVisible();
    expect(within(live).getByText("PRD Analyst Agent")).toBeVisible();
    expect(within(live).getByText("rag_search")).toBeVisible();
    expect(
      await within(live).findByRole("list", { name: "Skills of PRD Analyst Agent" }),
    ).toBeVisible();
    // Once the run is accepted the thread names the agent that is working instead of the generic line.
    expect(await within(getConversation()).findByText(/ is working\.\.\./)).toBeVisible();

    finishRun();

    await within(getConversation()).findByText("Show workflow activity");
    expect(followed).toEqual([LIVE_RUN_ID]);
    expect(screen.queryByText("Live activity")).not.toBeInTheDocument();
    await user.click(within(getConversation()).getByText("Show workflow activity"));
    const record = within(getConversation()).getByRole("region", { name: "Workflow activity" });
    expect(
      within(record).getByText("Completed", { selector: "span[class*='runStatus']" }),
    ).toBeVisible();
    expect(within(record).getByText("PRD Analyst Agent")).toBeVisible();
    expect(within(record).getByText("Tool Call:")).toBeVisible();
    expect(within(record).getByText("rag_search")).toBeVisible();
    // The journal, read for the result, arrived before the stream's last events.
    expect(within(record).getAllByText("The final answer").length).toBeGreaterThan(0);
  });

  it("fills in from the run's journal what the live stream missed", async () => {
    const { finishRun } = serveLongRun();
    registerRunEventSource({
      follow: async (_run, { onEvent }, _signal, finishedRun) => {
        onEvent(activityEvent(1, "RunStarted"));
        onEvent(activityEvent(2, "StepStarted", AGENT));
        await finishedRun;
      },
    });
    server.use(
      http.get(`${RUNS_URL}/${LIVE_RUN_ID}/journal`, () =>
        HttpResponse.json([
          { sequence: 2, type: "StepStarted", data: AGENT },
          {
            sequence: 3,
            type: "StepCompleted",
            data: { ...AGENT, state: JSON.stringify({ output: "The final answer" }) },
          },
          { sequence: 4, type: "RunCompleted", data: {} },
        ]),
      ),
    );
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Analyse the PRD");
    finishRun();

    await user.click(await within(getConversation()).findByText("Show workflow activity"));
    const record = within(getConversation()).getByRole("region", { name: "Workflow activity" });
    expect(
      within(record).getByText("Completed", { selector: "span[class*='runStatus']" }),
    ).toBeVisible();
    expect(
      within(record).getByText("Completed", { selector: "span[class*='badge']" }),
    ).toBeVisible();
    expect(within(record).getByText("4 events")).toBeVisible();
  });

  it("says why the panel is empty, then shows tool calls and the output as formatted text", async () => {
    const { finishRun } = serveLongRun();
    let deliver = () => undefined as void;
    registerRunEventSource({
      follow: async (_run, { onEvent, onNote }, _signal, finishedRun) => {
        onNote("Read 3 messages from the live stream, none for this run yet.");
        await new Promise<void>((resolve) => {
          deliver = resolve;
        });
        onNote(null);
        onEvent(
          activityEvent(1, "StepCompleted", {
            ...AGENT,
            state: JSON.stringify({
              output:
                "## Root Causes\n\n| Cause | Confidence |\n|---|---|\n| No central list | **Confirmed** |",
            }),
            toolCalls: [
              {
                id: "call-1",
                name: "rag_search",
                arguments: { query: "internship challenges" },
                result: "2 passages",
                durationMs: 1200,
              },
            ],
            model: "gpt-4o",
            usage: { inputTokens: 1250, outputTokens: 310 },
            duration: "00:00:04.2000000",
          }),
        );
        await finishedRun;
      },
    });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);
    await sendMessage(user, "Analyse the PRD");

    expect(
      await screen.findByText("Read 3 messages from the live stream, none for this run yet."),
    ).toBeVisible();

    deliver();

    const live = await screen.findByRole("region", { name: "Workflow activity" });
    expect(await within(live).findByRole("heading", { name: "Root Causes" })).toBeVisible();
    expect(within(live).getByRole("cell", { name: "Confirmed" })).toBeVisible();
    expect(within(live).getByText("rag_search")).toBeVisible();
    expect(within(live).getByText(/completed · 1\.2 s/)).toBeVisible();
    // The first agent's input is what was typed, not the instruction the run was given.
    expect(within(live).getByText("Analyse the PRD", { selector: "summary" })).toBeVisible();
    const agentUsage = within(live).getByRole("list", { name: "Usage of PRD Analyst Agent" });
    expect(within(agentUsage).getByText("gpt-4o")).toBeVisible();
    expect(within(agentUsage).getByText("1,560 tokens (1,250 in · 310 out)")).toBeVisible();
    expect(within(agentUsage).getByText("4.2 s")).toBeVisible();
    expect(within(live).getByRole("list", { name: "Usage of the workflow" })).toHaveTextContent(
      "1,560 tokens (1,250 in · 310 out)",
    );
    await user.click(within(live).getByText("rag_search"));
    // The arguments read as labelled fields, not JSON.
    expect(within(live).getByText("Query")).toBeVisible();
    expect(within(live).getByText("internship challenges")).toBeVisible();
    expect(within(live).getByText("2 passages")).toBeVisible();
    expect(
      screen.queryByText("Read 3 messages from the live stream, none for this run yet."),
    ).not.toBeInTheDocument();

    finishRun();
    await within(getConversation()).findByText("The final answer");
  });

  it("still reports the run's result, with its activity from the journal, when the stream can't be followed", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { finishRun } = serveLongRun();
    registerRunEventSource({ follow: () => Promise.reject(new Error("stream down")) });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);

    await sendMessage(user, "Analyse the PRD");
    finishRun();

    expect(await within(getConversation()).findByText("Show workflow activity")).toBeVisible();
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
  });
});

// ---------- Presentation of the result ----------

describe("workflow output presentation", () => {
  const OUTPUT_RUN_ID = "55555555-5555-4555-8555-555555555555";

  function serveCompletedRun(answer: string) {
    const run = { id: OUTPUT_RUN_ID, projectId: PROJECT_ID, workflowId: "w", status: "Completed" };
    server.use(
      http.post(RUNS_URL, () => HttpResponse.json(run, { status: 202 })),
      http.get(`${RUNS_URL}/${OUTPUT_RUN_ID}/journal`, () =>
        HttpResponse.json(stateJournal(answer)),
      ),
      http.get(`${RUNS_URL}/${OUTPUT_RUN_ID}/artifacts`, () => HttpResponse.json([])),
    );
  }

  it("renders a Markdown result as formatted content with Copy and Download", async () => {
    serveCompletedRun(
      "# Backlog\n\n| Story | Points |\n| --- | --- |\n| Login | 3 |\n\n- **Done**",
    );
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);

    await sendMessage(user, "Go");

    const conversation = within(getConversation());
    expect(await conversation.findByRole("heading", { name: "Backlog" })).toBeInTheDocument();
    expect(conversation.getByRole("table")).toBeInTheDocument();
    expect(conversation.getByText("Done").tagName).toBe("STRONG");
    expect(conversation.queryByText(/\*\*Done\*\*/)).not.toBeInTheDocument();
    const actions = within(conversation.getByRole("group", { name: "Output actions" }));
    expect(actions.getByRole("button", { name: "Copy" })).toBeEnabled();
    expect(actions.getByRole("button", { name: "Download" })).toBeEnabled();
  });

  it("lays out a JSON result as code", async () => {
    serveCompletedRun('{"epics":["Auth"],"count":1}');
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);

    await sendMessage(user, "Go");

    expect(await within(getConversation()).findByText("json")).toBeInTheDocument();
    expect(within(getConversation()).getByText(/"count": 1/)).toBeInTheDocument();
  });

  it("offers no output actions on a failure notice", async () => {
    serveInterruptedRun({ resume: () => HttpResponse.json({}) });
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW_NAME);

    await sendMessage(user, "Go");

    expect(
      await within(getConversation()).findByText(/The workflow was interrupted/),
    ).toBeInTheDocument();
    expect(
      within(getConversation()).queryByRole("group", { name: "Output actions" }),
    ).not.toBeInTheDocument();
  });
});
