import { screen, waitFor, within } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { renderApp } from "../../test/renderApp";
import { personaAllowing, setMockPersona } from "../../test/mocks/authzMocks";
import { MOCK_COMPLETED_RUN_ID, MOCK_FAILED_RUN_ID } from "../../test/mocks/historyMockData";
import { server } from "../../test/server";

// Resuming a stopped run from the History run list. The chat's side is in
// aiWorkspace/AiWorkspaceRuns.test.tsx; both words their refusals the same way (services/runResume).

const RUNS_PATH = "*/api/projects/:projectId/workflows/:workflowId/runs";
const RUN_PATH = "*/api/projects/:projectId/runs/:runId";
const RESUME_PATH = `${RUN_PATH}/resume`;
const RUN_START_PATH = "*/api/projects/:projectId/runs";

type ResumeState = { canResume: boolean; resumeReason?: string };

async function openWorkflow(user: ReturnType<typeof renderApp>["user"]) {
  await user.click(await screen.findByRole("button", { name: /PRD to Backlog/ }));
  return screen.findByRole("table", { name: "Runs of PRD to Backlog" });
}

/** The seeded runs, as the backend lists them with its verdict on resuming each. */
function serveRuns(resumeStates: Record<string, ResumeState>) {
  server.use(
    http.get(RUNS_PATH, () =>
      HttpResponse.json(
        [
          { id: MOCK_FAILED_RUN_ID, status: "Failed", currentStep: "analyze" },
          { id: MOCK_COMPLETED_RUN_ID, status: "Completed", currentStep: "stories" },
        ].map((run) => ({
          ...run,
          runBy: "subject-raj.patel",
          agent: "PRD Analyst Agent",
          duration: "00:00:03.5000000",
          createdAt: "2026-11-02T10:00:00Z",
          updatedAt: "2026-11-02T10:00:04Z",
          ...(resumeStates[run.id] ?? { canResume: false, resumeReason: "run.completed" }),
        })),
      ),
    ),
  );
}

function recordRequests() {
  const resumes: string[] = [];
  const starts: string[] = [];
  server.use(
    http.post(RESUME_PATH, ({ params }) => {
      resumes.push(String(params.runId));
      return HttpResponse.json(
        { id: String(params.runId), status: "Pending", currentStep: "analyze" },
        { status: 202 },
      );
    }),
    http.post(RUN_START_PATH, () => {
      starts.push("start");
      return new HttpResponse(null, { status: 500 });
    }),
  );
  return { resumes, starts };
}

function problem(status: number, code: string, detail: string) {
  return HttpResponse.json(
    { title: "Platform request rejected", detail, code },
    { status, headers: { "Content-Type": "application/problem+json" } },
  );
}

describe("History: resuming a run", () => {
  it("offers Resume only on runs the backend says can be resumed", async () => {
    serveRuns({
      [MOCK_FAILED_RUN_ID]: { canResume: true },
      [MOCK_COMPLETED_RUN_ID]: { canResume: false, resumeReason: "run.completed" },
    });
    const { user } = renderApp("/history");

    const table = await openWorkflow(user);

    const rows = within(table).getAllByRole("row");
    expect(within(rows[1]).getByRole("button", { name: /Resume run/ })).toBeEnabled();
    expect(within(rows[2]).queryByRole("button", { name: /Resume run/ })).not.toBeInTheDocument();
    // A finished run has nothing to explain; only a stopped one that can't continue does.
    expect(within(rows[2]).queryByText(/can't be resumed/)).not.toBeInTheDocument();
  });

  it("says, in words, why a failed run can't be resumed", async () => {
    serveRuns({
      [MOCK_FAILED_RUN_ID]: { canResume: false, resumeReason: "run.configuration_changed" },
    });
    const { user } = renderApp("/history");

    const table = await openWorkflow(user);

    const failedRow = within(table).getAllByRole("row")[1];
    expect(
      within(failedRow).getByText(
        "It can't be resumed: The project's configuration changed after this run started.",
      ),
    ).toBeInTheDocument();
    expect(within(table).queryByRole("button", { name: /Resume run/ })).not.toBeInTheDocument();
    expect(within(table).queryByText(/run\.configuration_changed/)).not.toBeInTheDocument();
  });

  it("resumes the listed run itself, never starts a new one, and opens it in the AI Workspace", async () => {
    serveRuns({ [MOCK_FAILED_RUN_ID]: { canResume: true } });
    const { resumes, starts } = recordRequests();
    const { user, router } = renderApp("/history");
    const table = await openWorkflow(user);

    await user.click(within(table).getByRole("button", { name: /Resume run/ }));

    await waitFor(() => expect(resumes).toEqual([MOCK_FAILED_RUN_ID]));
    expect(starts).toHaveLength(0);
    await waitFor(() => expect(router.state.location.pathname).toBe("/ai-workspace"));
    expect(
      await screen.findByText("The run was resumed from where it stopped."),
    ).toBeInTheDocument();
  });

  it("sends one request for a double click, and shows the button busy meanwhile", async () => {
    serveRuns({ [MOCK_FAILED_RUN_ID]: { canResume: true } });
    const { resumes } = recordRequests();
    // The request is still in flight when the second click lands.
    server.use(
      http.post(RESUME_PATH, async ({ params }) => {
        resumes.push(String(params.runId));
        await delay(300);
        return HttpResponse.json(
          { id: String(params.runId), status: "Pending", currentStep: "analyze" },
          { status: 202 },
        );
      }),
    );
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);
    const resume = within(table).getByRole("button", { name: /Resume run/ });

    await user.dblClick(resume);

    expect(resume).toBeDisabled();
    expect(resume).toHaveAttribute("aria-busy", "true");
    await waitFor(() => expect(resumes).toHaveLength(1));
    await screen.findByText("The run was resumed from where it stopped.");
    expect(resumes).toHaveLength(1);
  });

  it("re-reads the list after a refused resume, so the row shows what the backend says now", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveRuns({ [MOCK_FAILED_RUN_ID]: { canResume: true } });
    server.use(http.post(RESUME_PATH, () => problem(409, "run.not_resumable", "Refused.")));
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);
    let listReads = 0;
    server.use(
      http.get(RUNS_PATH, () => {
        listReads += 1;
        return HttpResponse.json([
          {
            id: MOCK_FAILED_RUN_ID,
            status: "Running",
            currentStep: "analyze",
            duration: "00:00:01",
            createdAt: "2026-11-02T10:00:00Z",
            updatedAt: "2026-11-02T10:00:05Z",
            canResume: false,
            resumeReason: "run.active",
          },
        ]);
      }),
    );

    await user.click(within(table).getByRole("button", { name: /Resume run/ }));

    await waitFor(() => expect(listReads).toBeGreaterThan(0));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /Resume run/ })).not.toBeInTheDocument(),
    );
    expect(
      within(await screen.findByRole("table", { name: /Runs of/ })).getByText("Running"),
    ).toBeInTheDocument();
  });

  it("explains a refusal in words and keeps the list as it is", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveRuns({ [MOCK_FAILED_RUN_ID]: { canResume: true } });
    server.use(
      http.post(RESUME_PATH, () =>
        problem(409, "run.not_resumable", "Run cannot be resumed (run.configuration_changed)."),
      ),
      http.get(RUN_PATH, () =>
        HttpResponse.json({
          id: MOCK_FAILED_RUN_ID,
          status: "Failed",
          canResume: false,
          resumeReason: "run.configuration_changed",
        }),
      ),
    );
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);

    await user.click(within(table).getByRole("button", { name: /Resume run/ }));

    expect(
      await screen.findByText(
        "It can't be resumed: The project's configuration changed after this run started.",
        { selector: "[role='alert'] span" },
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Run cannot be resumed \(/)).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Run details" })).not.toBeInTheDocument();
  });

  it("explains a missing permission when the backend refuses", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveRuns({ [MOCK_FAILED_RUN_ID]: { canResume: true } });
    server.use(http.post(RESUME_PATH, () => problem(403, "auth.forbidden", "Missing run.resume.")));
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);

    await user.click(within(table).getByRole("button", { name: /Resume run/ }));

    expect(await screen.findByText(/You don't have permission to resume runs/)).toBeInTheDocument();
  });

  it("follows the run instead of reporting an error when somebody else resumed it first", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveRuns({ [MOCK_FAILED_RUN_ID]: { canResume: true } });
    server.use(http.post(RESUME_PATH, () => problem(409, "run.already_running", "Executing.")));
    const { user, router } = renderApp("/history");
    const table = await openWorkflow(user);

    await user.click(within(table).getByRole("button", { name: /Resume run/ }));

    await waitFor(() => expect(router.state.location.pathname).toBe("/ai-workspace"));
    expect(screen.queryByText("This run is already running.")).not.toBeInTheDocument();
  });

  it("offers Resume to anyone who may run, with no separate resume permission", async () => {
    setMockPersona(personaAllowing(["run.start", "artifact.read"]));
    serveRuns({ [MOCK_FAILED_RUN_ID]: { canResume: true } });
    const { resumes } = recordRequests();
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);

    const resume = within(table).getByRole("button", { name: /Resume run/ });

    expect(resume).toBeEnabled();
    await user.click(resume);
    await waitFor(() => expect(resumes).toHaveLength(1));
  });

  it("disables Resume, with a reason, for someone who may not run", async () => {
    setMockPersona(personaAllowing(["artifact.read"]));
    serveRuns({ [MOCK_FAILED_RUN_ID]: { canResume: true } });
    const { resumes } = recordRequests();
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);

    const resume = within(table).getByRole("button", { name: /Resume run/ });

    expect(resume).toBeDisabled();
    expect(resume).toHaveAttribute("title", "You don't have permission to do this.");
    await user.click(resume);
    expect(resumes).toHaveLength(0);
  });

  it("still opens a run's journal from its row, resumable or not", async () => {
    serveRuns({ [MOCK_FAILED_RUN_ID]: { canResume: true } });
    const { user } = renderApp("/history");
    const table = await openWorkflow(user);

    await user.click(within(table).getAllByRole("button", { name: /View journal for run/ })[0]);

    expect(await screen.findByRole("dialog", { name: "Run details" })).toBeInTheDocument();
  });
});
