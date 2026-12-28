import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { beforeEach, describe, expect, it } from "vitest";
import { DUPLICATE_NAME_MESSAGE } from "../../../knowledge";
import { createAppStore } from "../../../../store/store";
import {
  MOCK_SEEDED_KNOWLEDGE_RUN_ID,
  mockKnowledgeApproveFailures,
  mockKnowledgeApproveRequests,
} from "../../../../test/mocks/knowledgeHandlers";
import { ApproveToKnowledge } from "./ApproveToKnowledge";

const PROJECT_ID = "project-healthcare-claims";

type User = ReturnType<typeof userEvent.setup>;

const fileName = () => screen.getByRole("textbox", { name: "File name" });

/** Opens the dialog, waits for the suggested name and saves under it. */
async function approveAndSave(user: User) {
  await user.click(await screen.findByRole("button", { name: "Approve & Save to Knowledge" }));
  await waitFor(() => expect(fileName()).toHaveValue("untitled-1"));
  await user.click(screen.getByRole("button", { name: "Save" }));
}

function renderButton(runId: string) {
  render(
    <Provider store={createAppStore()}>
      <ApproveToKnowledge run={{ projectId: PROJECT_ID, runId }} />
    </Provider>,
  );
  return userEvent.setup();
}

describe("ApproveToKnowledge", () => {
  beforeEach(() => {
    mockKnowledgeApproveFailures.length = 0;
    mockKnowledgeApproveRequests.length = 0;
  });

  it("saves the run's document under the suggested name and then shows it as saved", async () => {
    const user = renderButton("run-new");
    await approveAndSave(user);

    const saved = await screen.findByRole("button", { name: "Saved to Knowledge" });
    expect(saved).toBeDisabled();
    // Only the ids and the name are sent: the backend reads the document from the run.
    expect(mockKnowledgeApproveRequests).toEqual([
      { projectId: PROJECT_ID, workflowRunId: "run-new", title: "untitled-1" },
    ]);
  });

  it("sends one request however many times it is clicked", async () => {
    const user = renderButton("run-double");
    await user.click(await screen.findByRole("button", { name: "Approve & Save to Knowledge" }));
    await waitFor(() => expect(fileName()).toHaveValue("untitled-1"));
    await user.dblClick(screen.getByRole("button", { name: "Save" }));

    await screen.findByRole("button", { name: "Saved to Knowledge" });
    expect(mockKnowledgeApproveRequests).toHaveLength(1);
  });

  it("shows a run that was saved earlier as saved, without asking again", async () => {
    renderButton(MOCK_SEEDED_KNOWLEDGE_RUN_ID);

    expect(await screen.findByRole("button", { name: "Saved to Knowledge" })).toBeDisabled();
    expect(mockKnowledgeApproveRequests).toHaveLength(0);
  });

  it("warns about a name already in use and saves only once it is changed", async () => {
    const user = renderButton("run-duplicate");
    await user.click(await screen.findByRole("button", { name: "Approve & Save to Knowledge" }));
    await waitFor(() => expect(fileName()).toHaveFocus());
    await user.keyboard("refund POLICY");

    expect(await screen.findByRole("alert")).toHaveTextContent(DUPLICATE_NAME_MESSAGE);
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    expect(mockKnowledgeApproveRequests).toHaveLength(0);

    await user.type(fileName(), " v2");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByRole("button", { name: "Saved to Knowledge" });
  });

  it("shows the refusal when the name was taken after it was checked", async () => {
    const user = renderButton("run-raced");
    await user.click(await screen.findByRole("button", { name: "Approve & Save to Knowledge" }));
    await waitFor(() => expect(fileName()).toHaveFocus());
    // Saved at once, before the dialog's own check has run.
    await user.keyboard("Refund policy{Enter}");

    expect(await screen.findByRole("alert")).toHaveTextContent(DUPLICATE_NAME_MESSAGE);
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    expect(fileName()).toHaveValue("Refund policy");
  });

  it("reports a failure and lets the person retry", async () => {
    mockKnowledgeApproveFailures.push(500);
    const user = renderButton("run-retry");
    await approveAndSave(user);

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    const retry = screen.getByRole("button", { name: "Retry saving to Knowledge" });
    expect(retry).toBeEnabled();

    await user.click(retry);
    expect(fileName()).toHaveValue("untitled-1");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Saved to Knowledge" })).toBeDisabled(),
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(mockKnowledgeApproveRequests).toHaveLength(2);
  });
});
