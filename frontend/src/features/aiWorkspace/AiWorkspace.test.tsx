import { act, fireEvent, screen, within } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import { server } from "../../test/server";
import { chooseWorkflow } from "../../test/chooseWorkflow";
import { DOCUMENTS_UNAVAILABLE_MESSAGE } from "./submitValidation";

// The seeded "Healthcare Claims Platform" project has three enabled workflows.
const PROJECT_ID = "project-healthcare-claims";
const TEST_DESIGN_WORKFLOW = { id: "workflow-test-design", name: "Test Design Pipeline" };
const PRD_WORKFLOW = { id: "workflow-prd-to-backlog", name: "PRD to Backlog" };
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

function getFileInput(): HTMLInputElement {
  const fileInput = document.querySelector<HTMLInputElement>('input[type="file"]');
  if (!fileInput) throw new Error("File input not found");
  return fileInput;
}

function buildFile(name: string, type = "application/pdf", sizeBytes = 2048): File {
  const file = new File(["content"], name, { type });
  Object.defineProperty(file, "size", { value: sizeBytes });
  return file;
}

function attachFiles(...files: File[]) {
  fireEvent.change(getFileInput(), { target: { files } });
}

/** Replaces the draft (a chosen workflow pre-fills it with its description) and sends. */
async function sendMessage(user: TestUser, message: string) {
  await user.click(getMessageBox());
  await user.clear(getMessageBox());
  await user.paste(message);
  await user.click(screen.getByRole("button", { name: "Send" }));
}

function getConversation() {
  return screen.getByRole("log", { name: "Conversation" });
}

interface StartedRun {
  projectId: string;
  workflowId: string;
  instruction: string;
  hasFiles: boolean;
}

/**
 * Records every run the workspace starts. The resolver returns nothing, so the request still
 * reaches the mock API's own run handlers, which complete the run with an echo of the prompt.
 */
function recordStartedRuns(): StartedRun[] {
  const startedRuns: StartedRun[] = [];
  server.use(
    http.post(RUNS_URL, async ({ request, params }) => {
      const body = (await request.clone().json()) as {
        workflowId: string;
        instruction: string;
      };
      startedRuns.push({
        projectId: String(params.projectId),
        workflowId: body.workflowId,
        instruction: body.instruction,
        hasFiles: false,
      });
    }),
  );
  return startedRuns;
}

/** Holds every run start until `release()`, so a test can look at the in-progress state. */
function holdRunStarts() {
  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  server.use(http.post(RUNS_URL, () => gate));
  return release;
}

/** A run the API accepts but reports as `status`, with an optional journal. */
function serveRunWithStatus(status: string, journal: unknown[] = []) {
  const runId = "22222222-2222-4222-8222-222222222222";
  const run = { id: runId, projectId: PROJECT_ID, workflowId: "w", status };
  server.use(
    http.post(RUNS_URL, () => HttpResponse.json(run, { status: 202 })),
    http.get(`${RUNS_URL}/${runId}`, () => HttpResponse.json(run)),
    http.get(`${RUNS_URL}/${runId}/journal`, () => HttpResponse.json(journal)),
    http.get(`${RUNS_URL}/${runId}/artifacts`, () => HttpResponse.json([])),
  );
}

describe("landing", () => {
  it("greets the user and offers a clean, centered chat box with no dashboard panels", async () => {
    await renderWorkspace();

    expect(screen.getByText(/Good (morning|afternoon|evening), Michael\./)).toBeInTheDocument();
    expect(getMessageBox()).toHaveAttribute(
      "placeholder",
      "Describe what you want to accomplish...",
    );
    expect(screen.getByRole("button", { name: "Attach files" })).toBeEnabled();
    // The project (and its phases) are in the top bar, not in the chat box; the search belongs to the workflow view.
    expect(
      screen.queryByText("Healthcare Claims Platform", { selector: ".projectChip" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("search")).not.toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: "Agent Workflow" })).not.toBeInTheDocument();
    expect(screen.queryByText("Execution context")).not.toBeInTheDocument();
    expect(screen.queryByText("Recent AI activity")).not.toBeInTheDocument();
    expect(screen.queryByRole("log", { name: "Conversation" })).not.toBeInTheDocument();
  });

  it("offers Auto and the project's enabled workflows beside the project, and no suggestions", async () => {
    const { user } = await renderWorkspace();
    const selector = await screen.findByRole("combobox", { name: "Workflow" });
    expect(selector).toHaveTextContent("Auto");
    expect(screen.queryByRole("list", { name: "Suggested tasks" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Test Design Pipeline" })).not.toBeInTheDocument();

    await user.click(selector);

    await screen.findByRole("option", { name: /^PRD to Backlog/ });
    expect(
      screen.getAllByRole("option").map((option) => option.firstElementChild?.textContent),
    ).toEqual(["Auto", "PRD to Backlog", "Test Design Pipeline", "Code Review Flow"]);
    expect(screen.queryByRole("log", { name: "Conversation" })).not.toBeInTheDocument();
  });

  it("says so when the project has no workflows", async () => {
    server.use(http.get("*/projects/:projectId/workflows", () => HttpResponse.json([])));
    await renderWorkspace();

    expect(await screen.findByText("No workflows are available for this project.")).toBeVisible();
  });

  it("explains that inactive workflows must be activated before they can run", async () => {
    server.use(
      http.get("*/projects/:projectId/workflows", () =>
        HttpResponse.json([
          { id: "wf-a", name: "Draft flow", status: "Inactive", isEnabled: true },
          { id: "wf-b", name: "Old flow", isEnabled: false },
        ]),
      ),
    );
    await renderWorkspace();

    expect(await screen.findByText(/This project's 2 workflows are inactive\./)).toBeVisible();
    expect(screen.getByRole("link", { name: "Activate one in Workflows" })).toHaveAttribute(
      "href",
      "/workflows",
    );
  });

  it("never shows a previous project's workflows after a quick project switch", async () => {
    const workflowFor = (name: string) => [
      { id: name, name, description: `${name} description`, isEnabled: true },
    ];
    server.use(
      http.get("*/projects/:projectId/workflows", async ({ params }) => {
        const isFirstProject = params.projectId === "project-healthcare-claims";
        await delay(isFirstProject ? 400 : 20);
        return HttpResponse.json(workflowFor(isFirstProject ? "Slow workflow" : "Fast workflow"));
      }),
    );
    const { user } = await renderWorkspace();

    // The first project's (slow) request is still in flight when the project changes.
    await user.click(screen.getByRole("combobox", { name: /Active project/ }));
    await user.click(await screen.findByRole("option", { name: "Patient Portal Modernization" }));

    await user.click(await screen.findByRole("combobox", { name: "Workflow" }));
    expect(await screen.findByRole("option", { name: /^Fast workflow/ })).toBeVisible();
    await act(async () => {
      await delay(500);
    });
    expect(screen.getByRole("option", { name: /^Fast workflow/ })).toBeVisible();
    expect(screen.queryByRole("option", { name: /^Slow workflow/ })).not.toBeInTheDocument();
  });

  it("reports a failed workflow load and retries it", async () => {
    let shouldFail = true;
    server.use(
      http.get("*/projects/:projectId/workflows", () =>
        shouldFail ? new HttpResponse(null, { status: 500 }) : HttpResponse.json([]),
      ),
    );
    const { user } = await renderWorkspace();

    expect(await screen.findByRole("alert")).toHaveTextContent(/Something went wrong/);

    shouldFail = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByText("No workflows are available for this project.")).toBeVisible();
  });

  it("is reachable from the sidebar and marked as the current page", async () => {
    const { user } = renderApp("/llm-configuration");
    const navigation = await screen.findByRole("navigation", { name: "Main" });

    // a project destination appears once the backend has answered for the active project
    await user.click(await within(navigation).findByRole("link", { name: "AI Workspace" }));

    expect(
      await screen.findByRole("heading", { name: "AI Workspace", level: 1 }),
    ).toBeInTheDocument();
    expect(within(navigation).getByRole("link", { name: "AI Workspace" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("rejects an unauthenticated visitor without rendering the workspace", async () => {
    server.use(http.get("*/api/me", () => HttpResponse.json({}, { status: 401 })));
    renderApp("/ai-workspace");

    expect(await screen.findByRole("heading", { name: "Sign in to NEXORA" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "AI Workspace" })).not.toBeInTheDocument();
  });
});

describe("choosing a workflow", () => {
  it("shows the chosen workflow and moves the choice when another is picked", async () => {
    const { user } = await renderWorkspace();
    const selector = () => screen.getByRole("combobox", { name: "Workflow" });

    await chooseWorkflow(user, PRD_WORKFLOW.name);
    expect(selector()).toHaveTextContent(PRD_WORKFLOW.name);

    await chooseWorkflow(user, TEST_DESIGN_WORKFLOW.name);
    expect(selector()).toHaveTextContent(TEST_DESIGN_WORKFLOW.name);
    expect(getMessageBox()).toHaveValue("");

    await chooseWorkflow(user, "Auto");
    expect(selector()).toHaveTextContent("Auto");
  });

  it("does not carry a choice over to another project's workflows", async () => {
    const workflow = (id: string, name: string) => ({ id, name, status: "active" });
    server.use(
      http.get("*/projects/:projectId/workflows", ({ params }) =>
        HttpResponse.json({
          items:
            params.projectId === PROJECT_ID
              ? [workflow("a", "First"), workflow("b", "Second")]
              : [workflow("c", "Third"), workflow("d", "Fourth")],
        }),
      ),
    );
    const startedRuns = recordStartedRuns();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, "First");

    await user.click(screen.getByRole("combobox", { name: /Active project/ }));
    await user.click(await screen.findByRole("option", { name: "Patient Portal Modernization" }));

    // The other project's choice is gone: Auto again, which finds nothing for this message.
    expect(screen.getByRole("combobox", { name: "Workflow" })).toHaveTextContent("Auto");
    await sendMessage(user, "Hello");
    expect(await screen.findByText(/None of this project's workflows fits/)).toBeVisible();
    expect(startedRuns).toEqual([]);
  });
});

describe("sending a message", () => {
  it("refuses an empty message and says why", async () => {
    const startedRuns = recordStartedRuns();
    const { user } = await renderWorkspace();

    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Enter a message or attach a file before sending.",
    );
    expect(getMessageBox()).toBeInvalid();

    await user.click(getMessageBox());
    await user.paste("   ");
    await user.click(screen.getByRole("button", { name: "Send" }));
    expect(screen.queryByRole("log", { name: "Conversation" })).not.toBeInTheDocument();
    expect(startedRuns).toEqual([]);
  });

  it("runs the chosen workflow in the active project with the prompt, then shows its result", async () => {
    const startedRuns = recordStartedRuns();
    const releaseRun = holdRunStarts();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, TEST_DESIGN_WORKFLOW.name);

    await sendMessage(user, "Generate test cases");

    expect(within(getConversation()).getByRole("article", { name: "You" })).toHaveTextContent(
      "Generate test cases",
    );
    expect(within(getConversation()).getByText(WORKING_TEXT)).toBeInTheDocument();
    expect(screen.queryByText(/What would you like to work on/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    expect(getMessageBox()).toHaveValue("");

    releaseRun();
    expect(
      await within(getConversation()).findByText("Mock API response to: Generate test cases"),
    ).toBeInTheDocument();
    expect(within(getConversation()).queryByText(WORKING_TEXT)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
    expect(startedRuns).toEqual([
      {
        projectId: PROJECT_ID,
        workflowId: TEST_DESIGN_WORKFLOW.id,
        instruction: "Generate test cases",
        hasFiles: false,
      },
    ]);
  });

  it("keeps using the chosen workflow for later messages in the same chat", async () => {
    const startedRuns = recordStartedRuns();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW.name);
    await sendMessage(user, "First");
    await within(getConversation()).findByText("Mock API response to: First");

    await sendMessage(user, "Second");

    await within(getConversation()).findByText("Mock API response to: Second");
    expect(startedRuns.map((run) => run.workflowId)).toEqual([PRD_WORKFLOW.id, PRD_WORKFLOW.id]);
  });

  it("sends on Enter and keeps the new line on Shift + Enter", async () => {
    const startedRuns = recordStartedRuns();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW.name);
    await user.click(getMessageBox());
    await user.clear(getMessageBox());
    await user.keyboard("Create user stories{Shift>}{Enter}{/Shift}for payments");
    expect(getMessageBox()).toHaveValue("Create user stories\nfor payments");

    await user.keyboard("{Enter}");

    expect(await screen.findByRole("log", { name: "Conversation" })).toBeInTheDocument();
    expect(getMessageBox()).toHaveValue("");
    await within(getConversation()).findByText(/Mock API response to: Create user stories/);
    expect(startedRuns.map((run) => run.instruction)).toEqual([
      "Create user stories\nfor payments",
    ]);
  });

  it("shows a multi-line result with its line breaks kept", async () => {
    serveRunWithStatus("Completed", [
      {
        sequence: 1,
        type: "StepCompleted",
        data: { state: JSON.stringify({ answer: "Line one\nLine two" }) },
      },
    ]);
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW.name);

    await sendMessage(user, "Go");

    const result = await within(getConversation()).findByText(/Line one/);
    expect(result.textContent).toBe("Line one\nLine two");
  });

  it("ignores another message while a request is in progress", async () => {
    const startedRuns = recordStartedRuns();
    const releaseRun = holdRunStarts();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW.name);
    await sendMessage(user, "Generate test cases");

    await user.click(getMessageBox());
    await user.clear(getMessageBox());
    await user.paste("Analyze the PRD");
    await user.keyboard("{Enter}");
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    releaseRun();
    await within(getConversation()).findByText("Mock API response to: Generate test cases");
    expect(within(getConversation()).getAllByRole("article", { name: "You" })).toHaveLength(1);
    expect(startedRuns).toHaveLength(1);
  });

  it("reports a failed start and resends the same message on Try again", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const startedRuns = recordStartedRuns();
    server.use(http.post(RUNS_URL, () => new HttpResponse(null, { status: 500 }), { once: true }));
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW.name);

    await sendMessage(user, "Generate test cases");

    expect(
      await within(getConversation()).findByText(/Something went wrong on our side/),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
    // A failed POST is never repeated behind the person's back.
    expect(startedRuns).toEqual([]);

    await user.click(screen.getByRole("button", { name: "Try again" }));

    await within(getConversation()).findByText("Mock API response to: Generate test cases");
    expect(screen.getAllByRole("article", { name: "You" })).toHaveLength(2);
    expect(startedRuns).toHaveLength(1);
  });

  it("explains a refusal from the backend in its own words", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    server.use(
      http.post(RUNS_URL, () =>
        HttpResponse.json(
          { title: "Forbidden", detail: "You are not assigned to this project.", code: "x" },
          { status: 403, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW.name);

    await sendMessage(user, "Go");

    expect(
      await within(getConversation()).findByText("You are not assigned to this project."),
    ).toBeInTheDocument();
  });

  it("reports a run that failed, with the reason the backend recorded", async () => {
    serveRunWithStatus("Failed", [
      { sequence: 3, type: "RunFailed", data: { code: "step.unhandled" } },
    ]);
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW.name);

    await sendMessage(user, "Go");

    expect(
      await within(getConversation()).findByText("The workflow failed (step.unhandled)."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
  });

  it("does not present a malformed response as a success", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    server.use(http.post(RUNS_URL, () => HttpResponse.json({ unexpected: true }, { status: 202 })));
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW.name);

    await sendMessage(user, "Go");

    expect(
      await within(getConversation()).findByText("Received an invalid run from the server."),
    ).toBeInTheDocument();
    expect(within(getConversation()).queryByText(/Mock API response/)).not.toBeInTheDocument();
  });

  it("drops the result of a request that was cleared with New chat", async () => {
    const releaseRun = holdRunStarts();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW.name);
    await sendMessage(user, "Generate test cases");
    await within(getConversation()).findByText(WORKING_TEXT);

    await user.click(screen.getByRole("button", { name: "New chat" }));
    await act(async () => {
      releaseRun();
      await delay(100);
    });

    expect(screen.queryByRole("log", { name: "Conversation" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Mock API response/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
  });
});

describe("attachments", () => {
  // Node's own URL.createObjectURL rejects jsdom files, so previews are stubbed and restored.
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;

  beforeEach(() => {
    Object.assign(URL, {
      createObjectURL: (file: File) => `blob:${file.name}`,
      revokeObjectURL: () => undefined,
    });
  });

  afterEach(() => {
    Object.assign(URL, {
      createObjectURL: originalCreateObjectURL,
      revokeObjectURL: originalRevokeObjectURL,
    });
  });

  it("previews attached files in the composer and lets the user remove them", async () => {
    const { user } = await renderWorkspace();

    attachFiles(
      buildFile("PRD_Claims.pdf", "application/pdf", 3 * 1024 * 1024),
      buildFile(
        "notes.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      ),
    );

    const attached = within(screen.getByRole("list", { name: "Attached files" }));
    expect(attached.getByText("PRD_Claims.pdf")).toBeInTheDocument();
    expect(attached.getByText("3.0 MB")).toBeInTheDocument();
    expect(attached.getByText("notes.docx")).toBeInTheDocument();

    await user.click(attached.getByRole("button", { name: "Remove notes.docx" }));

    expect(attached.queryByText("notes.docx")).not.toBeInTheDocument();
    expect(attached.getByText("PRD_Claims.pdf")).toBeInTheDocument();
  });

  it("rejects unsupported and oversized files with a reason and keeps the valid ones", async () => {
    await renderWorkspace();

    attachFiles(
      buildFile("good.pdf"),
      buildFile("tool.exe", "application/octet-stream"),
      buildFile("huge.pdf", "application/pdf", 11 * 1024 * 1024),
    );

    expect(screen.getByRole("alert")).toHaveTextContent("tool.exe isn't a supported file type.");
    expect(screen.getByRole("alert")).toHaveTextContent("huge.pdf is larger than 10 MB.");
    expect(
      within(screen.getByRole("list", { name: "Attached files" })).getAllByRole("listitem"),
    ).toHaveLength(1);
  });

  it("limits how many files can be attached", async () => {
    await renderWorkspace();

    attachFiles(...["a", "b", "c", "d", "e", "f"].map((name) => buildFile(`${name}.pdf`)));

    expect(screen.getByRole("alert")).toHaveTextContent("You can attach up to 5 files.");
    expect(
      within(screen.getByRole("list", { name: "Attached files" })).getAllByRole("listitem"),
    ).toHaveLength(5);
  });

  it("will not send attached documents, says why, and leaves message and files in place", async () => {
    const startedRuns = recordStartedRuns();
    const { user } = await renderWorkspace();
    await chooseWorkflow(user, PRD_WORKFLOW.name);
    attachFiles(buildFile("PRD_Claims.pdf"));

    await sendMessage(user, "Analyze the PRD");

    expect(screen.getByRole("alert")).toHaveTextContent(DOCUMENTS_UNAVAILABLE_MESSAGE);
    expect(screen.queryByRole("log", { name: "Conversation" })).not.toBeInTheDocument();
    expect(getMessageBox()).toHaveValue("Analyze the PRD");
    expect(screen.getByText("PRD_Claims.pdf")).toBeInTheDocument();
    expect(startedRuns).toEqual([]);

    // Removing the document makes the same message sendable.
    await user.click(screen.getByRole("button", { name: "Remove PRD_Claims.pdf" }));
    await user.click(screen.getByRole("button", { name: "Send" }));

    await within(getConversation()).findByText("Mock API response to: Analyze the PRD");
    expect(startedRuns).toHaveLength(1);
    expect(startedRuns[0].hasFiles).toBe(false);
  });
});
