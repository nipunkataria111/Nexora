import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { beforeEach, describe, expect, it } from "vitest";
import { createAppStore } from "../../store/store";
import { approveKnowledgeDocument } from "../knowledge";
import { mockKnowledgeApproveRequests } from "../../test/mocks/knowledgeHandlers";
import { RunJournal } from "./components/RunJournal";
import type { RunJournalModel, WorkflowRun } from "./types";

const APPROVE = "Approve & Save to Knowledge";
const fileName = () => screen.getByRole("textbox", { name: "File name" });

const model: RunJournalModel = {
  request: null,
  steps: [],
  output: { items: [{ label: "Writer", text: "# Backlog" }], artifacts: [] },
  runEvents: [],
  failure: null,
  tokenUsage: null,
  startedAt: null,
  endedAt: null,
  eventCount: 1,
};

function renderDetails(status: string) {
  const run: WorkflowRun = {
    id: `run-history-${status}`,
    status,
    runBy: "",
    runByName: "",
    agent: "",
    currentStep: "",
    durationSeconds: null,
    createdAt: null,
    updatedAt: null,
    canResume: false,
    resumeReason: "",
    failureCode: "",
  };
  render(
    <Provider store={createAppStore()}>
      <RunJournal
        projectId="project-healthcare-claims"
        run={run}
        userNames={{}}
        model={model}
        isLoading={false}
        errorMessage={null}
        onReload={() => undefined}
        onClose={() => undefined}
      />
    </Provider>,
  );
  return userEvent.setup();
}

describe("History run output approval", () => {
  beforeEach(() => {
    mockKnowledgeApproveRequests.length = 0;
  });

  it("saves a completed run's output to Knowledge for that run and project", async () => {
    const user = renderDetails("Completed");

    await user.click(await screen.findByRole("button", { name: APPROVE }));
    await waitFor(() => expect(fileName()).toHaveValue("untitled-1"));
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("button", { name: "Saved to Knowledge" })).toBeDisabled();
    expect(mockKnowledgeApproveRequests).toEqual([
      {
        projectId: "project-healthcare-claims",
        workflowRunId: "run-history-Completed",
        title: "untitled-1",
      },
    ]);
  });

  it("saves under the typed name, and saves nothing when cancelled", async () => {
    const user = renderDetails("Completed");

    await user.click(await screen.findByRole("button", { name: APPROVE }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(mockKnowledgeApproveRequests).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: APPROVE }));
    await waitFor(() => expect(fileName()).toHaveFocus());
    // The suggestion is selected, so typing replaces it.
    await user.keyboard("Claims backlog{Enter}");

    await screen.findByRole("button", { name: "Saved to Knowledge" });
    expect(mockKnowledgeApproveRequests).toEqual([
      expect.objectContaining({ title: "Claims backlog" }),
    ]);
  });

  it("numbers the default name after the ones already saved", async () => {
    await approveKnowledgeDocument("project-healthcare-claims", "run-earlier", "untitled-4");
    const user = renderDetails("Completed");

    await user.click(await screen.findByRole("button", { name: APPROVE }));

    await waitFor(() => expect(fileName()).toHaveValue("untitled-5"));
  });

  it("does not offer approval for a run that did not complete", () => {
    renderDetails("Failed");

    expect(screen.getByRole("region", { name: "Run output" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: APPROVE })).not.toBeInTheDocument();
  });
});
