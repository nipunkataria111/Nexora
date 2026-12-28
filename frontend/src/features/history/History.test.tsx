import { act, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import {
  MOCK_COMPLETED_RUN_ID,
  MOCK_EMPTY_JOURNAL_RUN_ID,
  MOCK_FAILED_RUN_ID,
  MOCK_HISTORY_WORKFLOW_ID,
} from "../../test/mocks/historyMockData";
import { server } from "../../test/server";
import { switchActiveProject } from "../projects";

const RUNS_PATH = "*/api/projects/:projectId/workflows/:workflowId/runs";
const JOURNAL_PATH = "*/api/projects/:projectId/runs/:runId/journal";

async function openWorkflow(user: ReturnType<typeof renderApp>["user"], name = "PRD to Backlog") {
  await user.click(await screen.findByRole("button", { name: new RegExp(name) }));
  return screen.findByRole("table", { name: `Runs of ${name}` });
}

function getJournalPanel() {
  return screen.getByRole("dialog", { name: "Run details" });
}

describe("History", () => {
  it("replaces the placeholder with the project's workflows and asks for a workflow", async () => {
    renderApp("/history");

    // first render: the page is lazily loaded once the backend has answered what may be opened in the active project
    expect(
      await screen.findByRole(
        "heading",
        { level: 1, name: "History" },
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Under development/)).not.toBeInTheDocument();
    const list = await screen.findByRole("list", { name: "Workflows" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(4);
    expect(screen.getByText("Select a workflow to see its runs.")).toBeInTheDocument();
    expect(screen.getByText(/Past runs of Healthcare Claims Platform/)).toBeInTheDocument();
  });

  it("filters the workflow list by search text", async () => {
    const { user } = renderApp("/history");
    const list = await screen.findByRole("list", { name: "Workflows" });

    await user.type(screen.getByRole("searchbox", { name: "Search workflows" }), "code");
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);
    expect(within(list).getByText("Code Review Flow")).toBeInTheDocument();
  });

  it("lists a workflow's runs with status, run id, start time and duration", async () => {
    const { user, router } = renderApp("/history");
    const table = await openWorkflow(user);

    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual(["Status", "Started", "Duration", "Run by", "Action"]);
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(4); // header + 3 runs, newest first
    expect(within(rows[1]).getByText("Pending")).toBeInTheDocument();
    expect(within(rows[2]).getByText("Failed")).toBeInTheDocument();
    expect(within(rows[2]).getByText("3.5s")).toBeInTheDocument();
    expect(within(rows[3]).getByText("Completed")).toBeInTheDocument();
    expect(within(rows[3]).getByText("1m 48s")).toBeInTheDocument();
    expect(within(rows[3]).getByText("Raj Patel")).toBeInTheDocument();
    // A user who is no longer a member keeps the id the backend sent, never a guess.
    expect(within(rows[2]).getByText("subject-left-the-project")).toBeInTheDocument();
    expect(within(rows[3]).getByRole("button", { name: /View journal for run/ })).toHaveAttribute(
      "title",
      MOCK_COMPLETED_RUN_ID,
    );
    expect(router.state.location.search).toBe(`?workflow=${MOCK_HISTORY_WORKFLOW_ID}`);
    // Details open in a dialog only once a run is chosen.
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("names a user who is no longer a member from the user list", async () => {
    server.use(
      http.get("*/api/admin/users", () =>
        HttpResponse.json([
          {
            subject: "subject-left-the-project",
            email: "former@example.com",
            displayName: "Former Member",
            status: "Approved",
          },
        ]),
      ),
    );
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);

    expect(await within(table).findByText("Former Member")).toBeInTheDocument();
    expect(within(table).getByText("Raj Patel")).toBeInTheDocument();
  });

  it("falls back to the user id when neither the members nor the user list can be read", async () => {
    server.use(
      http.get("*/api/projects/:projectId/members", () =>
        HttpResponse.json({ title: "forbidden" }, { status: 403 }),
      ),
      http.get("*/api/admin/users", () =>
        HttpResponse.json({ title: "forbidden" }, { status: 403 }),
      ),
    );
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);

    expect(await within(table).findByText("subject-raj.patel")).toBeInTheDocument();
  });

  it("shows the name the backend sends with a run, without needing any user list", async () => {
    server.use(
      http.get(RUNS_PATH, () =>
        HttpResponse.json([
          {
            id: MOCK_COMPLETED_RUN_ID,
            runBy: "subject-unknown",
            runByName: "Named By Backend",
            status: "Completed",
            duration: "00:00:05",
            createdAt: "2026-11-01T09:00:00Z",
            updatedAt: "2026-11-01T09:00:05Z",
          },
        ]),
      ),
      http.get("*/api/projects/:projectId/members", () =>
        HttpResponse.json({ title: "forbidden" }, { status: 403 }),
      ),
      http.get("*/api/admin/users", () =>
        HttpResponse.json({ title: "forbidden" }, { status: 403 }),
      ),
    );
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);

    expect(await within(table).findByText("Named By Backend")).toBeInTheDocument();
  });

  it("shows an empty state for a workflow that has never run", async () => {
    const { user } = renderApp("/history");
    await user.click(await screen.findByRole("button", { name: /Test Design Pipeline/ }));

    expect(await screen.findByText("This workflow has not been run yet.")).toBeInTheDocument();
  });

  it("opens the journal of a run: steps in order, with status, output and the data they received", async () => {
    const { user, router } = renderApp("/history");
    const table = await openWorkflow(user);

    await user.click(within(table).getAllByRole("button", { name: /View journal for run/ })[2]);

    const journal = getJournalPanel();
    expect(await within(journal).findByText("PRD Analyst Agent")).toBeInTheDocument();
    expect(router.state.location.search).toContain(`run=${MOCK_COMPLETED_RUN_ID}`);
    expect(within(journal).getByText(`Run ${MOCK_COMPLETED_RUN_ID}`)).toBeInTheDocument();

    const stepList = within(journal).getByRole("list", { name: "Steps in execution order" });
    const [analysisStep, storiesStep] = within(stepList).getAllByRole("listitem");
    expect(within(analysisStep).getByText("Step 1")).toBeInTheDocument();
    expect(within(analysisStep).getByText("Completed")).toBeInTheDocument();
    expect(within(storiesStep).getByText("Story Writer Agent")).toBeInTheDocument();

    // Completed steps start collapsed; opening one shows what it produced.
    expect(within(analysisStep).queryByText("analysis")).not.toBeInTheDocument();
    await user.click(within(analysisStep).getByRole("button", { name: /PRD Analyst Agent/ }));
    expect(within(analysisStep).getByText("analysis")).toBeInTheDocument();
    expect(
      within(analysisStep).getByText("Three epics: intake, review, payout."),
    ).toBeInTheDocument();
    // Tool calls show the tool's name (from the step's tool list), and the step its type, not ids.
    const toolCalls = within(analysisStep).getByText("Tool calls").closest("details");
    expect(toolCalls).not.toBeNull();
    expect(within(toolCalls as HTMLElement).getByText("Read document")).toBeInTheDocument();
    expect(
      within(toolCalls as HTMLElement).queryByText("tool-read-document"),
    ).not.toBeInTheDocument();
    const analysisHeader = within(analysisStep).getByRole("button", { name: /PRD Analyst Agent/ });
    expect(analysisHeader).toHaveTextContent("Agent");
    expect(analysisHeader).not.toHaveTextContent("analyze");

    // Everything else the backend recorded for the step is shown, nothing is dropped.
    expect(within(analysisStep).getByText("Agent time").nextElementSibling).toHaveTextContent(
      "20.6s",
    );
    expect(within(analysisStep).getByText("Analyse the attached PRD.")).toBeInTheDocument();
    expect(within(analysisStep).getAllByText("Read document")).toHaveLength(2);
    expect(within(analysisStep).getByText("PRD Analysis")).toBeInTheDocument();
    await user.click(within(analysisStep).getByText("Other recorded fields"));
    // Listed under "Other recorded fields" (and again, as recorded, in the raw journal events).
    expect(within(analysisStep).getAllByText("modelVersion").length).toBeGreaterThan(0);
    expect(within(analysisStep).getAllByText("model-2026-10").length).toBeGreaterThan(0);
    expect(within(analysisStep).getAllByText("Three epics: intake, review, payout.")).toHaveLength(
      1,
    );

    // The next step's input names the step it came from.
    await user.click(within(storiesStep).getByRole("button", { name: /Story Writer Agent/ }));
    await user.click(within(storiesStep).getByText(/Input · what the step received/));
    expect(within(storiesStep).getByText("from step 1 · PRD Analyst Agent")).toBeInTheDocument();

    expect(within(journal).getByText("1m 48s")).toBeInTheDocument();
    expect(within(journal).getByText("2 completed")).toBeInTheDocument();

    // Tokens: per step in its header and details, and the run's total in the summary.
    expect(within(journal).getByText("4,000 (3,200 in · 800 out)")).toBeInTheDocument();
    expect(within(analysisStep).getByText("1,500 tokens")).toBeInTheDocument();
    expect(within(analysisStep).getByText("Input tokens").nextElementSibling).toHaveTextContent(
      "1,200",
    );
    expect(within(storiesStep).getByText("2,500 tokens")).toBeInTheDocument();
  });

  it("shows what the whole run produced above its steps", async () => {
    renderApp(`/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${MOCK_COMPLETED_RUN_ID}`);

    const journal = await screen.findByRole("dialog", { name: "Run details" });
    const output = await within(journal).findByRole("region", { name: "Run output" });
    // One final result (the last step's), not a list of every step's data.
    expect(within(output).getByText(/As a claimant I can upload a claim/)).toBeInTheDocument();
    expect(within(output).queryByText(/from step/)).not.toBeInTheDocument();
    expect(within(output).queryByText(/Three epics/)).not.toBeInTheDocument();
    expect(within(output).getByText("backlog.csv")).toBeInTheDocument();
  });

  it("shows the run's prompt and attached documents above its output", async () => {
    const { user } = renderApp(
      `/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${MOCK_COMPLETED_RUN_ID}`,
    );

    const journal = await screen.findByRole("dialog", { name: "Run details" });
    const request = await within(journal).findByRole("region", { name: "Run request" });
    expect(within(request).getByText("Turn the claims PRD into a backlog.")).toBeVisible();
    expect(within(request).queryByText(/document_id/)).not.toBeInTheDocument();
    const documents = within(request).getByRole("list", { name: "Attached documents" });
    expect(within(documents).getByText("PRD_Claims.pdf")).toBeInTheDocument();
    // The request comes before the output.
    const output = within(journal).getByRole("region", { name: "Run output" });
    expect(request.compareDocumentPosition(output) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    // A long prompt can be folded away.
    await user.click(within(request).getByText("Prompt"));
    expect(within(request).getByText("Turn the claims PRD into a backlog.")).not.toBeVisible();
  });

  it("names a tool call the journal identifies only by id from the project's tools", async () => {
    const toolId = "0b99673b-68fc-43b3-9a13-0dcb3df26ca8";
    let toolListRequests = 0;
    server.use(
      http.get(JOURNAL_PATH, () =>
        HttpResponse.json([
          { sequence: 1, type: "RunStarted", timestamp: "2026-11-01T09:00:00Z", data: {} },
          {
            sequence: 2,
            type: "StepStarted",
            timestamp: "2026-11-01T09:00:01Z",
            data: { stepId: "step-draft-x", type: "Agent", agentName: "Researcher" },
          },
          { sequence: 3, type: "ToolCalled", timestamp: "2026-11-01T09:00:02Z", data: { toolId } },
          {
            sequence: 4,
            type: "ToolCompleted",
            timestamp: "2026-11-01T09:00:03Z",
            data: { toolId },
          },
          {
            sequence: 5,
            type: "StepCompleted",
            timestamp: "2026-11-01T09:00:04Z",
            data: { stepId: "step-draft-x", state: "{}" },
          },
        ]),
      ),
      http.get("*/api/projects/:projectId/tools", () => {
        toolListRequests += 1;
        return HttpResponse.json([{ id: toolId, name: "rag_search", enabled: true }]);
      }),
    );
    const { user } = renderApp(
      `/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${MOCK_COMPLETED_RUN_ID}`,
    );

    const journal = await screen.findByRole("dialog", { name: "Run details" });
    await user.click(await within(journal).findByRole("button", { name: /Researcher/ }));
    expect(await within(journal).findByText("rag_search")).toBeInTheDocument();
    const toolCalls = within(journal).getByText("Tool calls").closest("details") as HTMLElement;
    expect(within(toolCalls).queryByText(toolId)).not.toBeInTheDocument();
    expect(toolListRequests).toBe(1);
  });

  it("says so when a failed run produced no output", async () => {
    renderApp(`/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${MOCK_FAILED_RUN_ID}`);

    const output = await screen.findByRole("region", { name: "Run output" });
    expect(within(output).getByText("No output was recorded for this run.")).toBeInTheDocument();
  });

  it("closes the details dialog and drops the run from the URL", async () => {
    const { user, router } = renderApp(
      `/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${MOCK_COMPLETED_RUN_ID}`,
    );
    const journal = await screen.findByRole("dialog", { name: "Run details" });

    await user.click(within(journal).getByRole("button", { name: "Close" }));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(router.state.location.search).toBe(`?workflow=${MOCK_HISTORY_WORKFLOW_ID}`);
    expect(screen.getByRole("table", { name: "Runs of PRD to Backlog" })).toBeInTheDocument();
  });

  it("opens a failed step on its own and explains the failure", async () => {
    const { user } = renderApp(
      `/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${MOCK_FAILED_RUN_ID}`,
    );

    const journal = await screen.findByRole("dialog", { name: "Run details" });
    const alerts = await within(journal).findAllByRole("alert");
    expect(alerts.map((alert) => alert.textContent).join(" ")).toContain(
      "The model provider rejected the request.",
    );
    expect(within(journal).getByText(/Failed at PRD Analyst Agent/)).toBeInTheDocument();
    expect(within(journal).getByText("1 failed")).toBeInTheDocument();
    expect(await within(journal).findAllByText("model.rate_limited")).not.toHaveLength(0);

    await user.click(within(journal).getByRole("button", { name: "Collapse all" }));
    expect(within(journal).queryByText("model.rate_limited", { selector: "strong" })).toBe(null);
  });

  it("shows a message when a run has no journal entries", async () => {
    renderApp(`/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${MOCK_EMPTY_JOURNAL_RUN_ID}`);

    expect(
      await screen.findByText(/No journal entries were recorded for this run/),
    ).toBeInTheDocument();
  });

  it("restores the selection from the URL", async () => {
    renderApp(`/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${MOCK_COMPLETED_RUN_ID}`);

    const journal = await screen.findByRole("dialog", { name: "Run details" });
    expect(await within(journal).findByText("PRD Analyst Agent")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /PRD to Backlog/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("drops a workflow or run the project does not have instead of requesting it", async () => {
    const { router } = renderApp("/history?workflow=gone&run=also-gone");

    await screen.findByRole("list", { name: "Workflows" });
    await waitFor(() => expect(router.state.location.search).toBe(""));
    expect(screen.getByText("Select a workflow to see its runs.")).toBeInTheDocument();
  });

  it("clears the selection when another project is chosen", async () => {
    const { store, router } = renderApp(
      `/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${MOCK_COMPLETED_RUN_ID}`,
    );
    await screen.findByRole("dialog", { name: "Run details" });

    act(() => {
      store.dispatch(switchActiveProject("project-patient-portal"));
    });

    expect(await screen.findByText("This project has no workflows yet.")).toBeInTheDocument();
    await waitFor(() => expect(router.state.location.search).toBe(""));
    expect(screen.queryByRole("dialog", { name: "Run details" })).not.toBeInTheDocument();
  });

  it("offers a retry when the workflow list can't be loaded", async () => {
    server.use(
      http.get("*/api/projects/:projectId/workflows", () =>
        HttpResponse.json({ title: "down" }, { status: 503 }),
      ),
    );
    renderApp("/history");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side. Please try again.");
    expect(within(alert).getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("offers a retry when the runs can't be loaded, then recovers", async () => {
    server.use(http.get(RUNS_PATH, () => HttpResponse.json({ title: "down" }, { status: 503 })));
    const { user } = renderApp("/history");
    await user.click(await screen.findByRole("button", { name: /PRD to Backlog/ }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side. Please try again.");

    server.resetHandlers();
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("table", { name: "Runs of PRD to Backlog" }),
    ).toBeInTheDocument();
  });

  it("offers a retry when the journal can't be loaded", async () => {
    server.use(http.get(JOURNAL_PATH, () => HttpResponse.json({ title: "down" }, { status: 503 })));
    renderApp(`/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${MOCK_COMPLETED_RUN_ID}`);

    const journal = await screen.findByRole("dialog", { name: "Run details" });
    expect(await within(journal).findByRole("alert")).toHaveTextContent(
      "Something went wrong on our side.",
    );
    expect(within(journal).getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("reads a long journal page by page", async () => {
    const requestedAfter: string[] = [];
    server.use(
      http.get(JOURNAL_PATH, ({ request }) => {
        const after = new URL(request.url).searchParams.get("after") ?? "0";
        requestedAfter.push(after);
        const events = Array.from({ length: 450 }, (_, index) => index + 1)
          .filter((sequence) => sequence > Number(after))
          .slice(0, 200)
          .map((sequence) => ({
            sequence,
            type: "Note",
            timestamp: "2026-11-01T09:00:00Z",
            data: {},
          }));
        return HttpResponse.json(events);
      }),
    );
    renderApp(`/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${MOCK_COMPLETED_RUN_ID}`);

    await waitFor(() => expect(requestedAfter).toEqual(["0", "200", "400", "450"]));
    expect(await screen.findAllByText("450")).not.toHaveLength(0);
  });
});

describe("History: paged runs", () => {
  /** `count` runs of the seeded workflow, newest first, a minute apart; the oldest is the seeded completed run. */
  function seedRuns(count: number) {
    const runs = Array.from({ length: count }, (_, index) => ({
      id: index === count - 1 ? MOCK_COMPLETED_RUN_ID : `run-${index + 1}`,
      runBy: "",
      status: "Completed",
      duration: "00:00:05",
      createdAt: new Date(Date.UTC(2026, 10, 10, 12, 0) - index * 60_000).toISOString(),
      updatedAt: new Date(Date.UTC(2026, 10, 10, 12, 0) - index * 60_000).toISOString(),
    }));
    const requestedPages: string[] = [];
    server.use(
      http.get(RUNS_PATH, ({ request }) => {
        const query = new URL(request.url).searchParams;
        const page = Number(query.get("page"));
        const pageSize = Number(query.get("pageSize"));
        requestedPages.push(`${page}/${pageSize}`);
        return HttpResponse.json(runs.slice((page - 1) * pageSize, page * pageSize));
      }),
    );
    return requestedPages;
  }

  it("shows the latest 10 runs and reads older ones only when asked", async () => {
    const requestedPages = seedRuns(12);
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);

    expect(within(table).getAllByRole("row")).toHaveLength(11); // header + 10
    expect(requestedPages).toEqual(["1/10"]);

    await user.click(screen.getByRole("button", { name: "Load older runs" }));
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(13));
    expect(requestedPages).toEqual(["1/10", "2/10"]);
    // A short page is the last one: nothing older to offer.
    expect(screen.queryByRole("button", { name: "Load older runs" })).not.toBeInTheDocument();
  });

  it("offers no older runs when the first page isn't full", async () => {
    const requestedPages = seedRuns(4);
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);

    expect(within(table).getAllByRole("row")).toHaveLength(5);
    expect(screen.queryByRole("button", { name: "Load older runs" })).not.toBeInTheDocument();
    expect(requestedPages).toEqual(["1/10"]);
  });

  it("opens a linked run that is on an older page", async () => {
    const requestedPages = seedRuns(12);
    const { router } = renderApp(
      `/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${MOCK_COMPLETED_RUN_ID}`,
    );

    expect(await screen.findByRole("dialog", { name: "Run details" })).toBeInTheDocument();
    expect(requestedPages).toEqual(["1/10", "2/10"]);
    expect(router.state.location.search).toContain(`run=${MOCK_COMPLETED_RUN_ID}`);
  });

  it("shows the failure code of a stopped run", async () => {
    server.use(
      http.get(RUNS_PATH, () =>
        HttpResponse.json([
          {
            id: MOCK_FAILED_RUN_ID,
            status: "Failed",
            failureCode: "provider.http.504",
            canResume: true,
            createdAt: "2026-11-01T09:00:00Z",
          },
        ]),
      ),
    );
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);

    expect(within(table).getByText("provider.http.504")).toBeVisible();
  });
});
