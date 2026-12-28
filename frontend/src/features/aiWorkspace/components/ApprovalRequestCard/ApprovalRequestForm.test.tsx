import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AppError } from "../../../../errors";
import type { PendingApproval } from "../../approvals/runApprovals";
import { APPROVAL_STARTER_ONLY_MESSAGE } from "../../thread/workspaceCopy";
import { ApprovalRequestForm } from "./ApprovalRequestCard";

const APPROVAL: PendingApproval = {
  approvalId: "a-1",
  agentId: "agent-1",
  stepId: "draft",
  toolName: "tracker__create",
  arguments: "",
};

describe("approving a call that uses the starter's own account", () => {
  it("tells someone else why they can't approve it, and still lets them reject", async () => {
    const onDecide = vi.fn().mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(
      <ApprovalRequestForm approval={{ ...APPROVAL, isStarterOnly: true }} onDecide={onDecide} />,
    );

    expect(screen.getByText(APPROVAL_STARTER_ONLY_MESSAGE)).toBeVisible();
    const approve = screen.getByRole("button", { name: "Approve" });
    expect(approve).toBeDisabled();
    expect(approve).toHaveAccessibleDescription(APPROVAL_STARTER_ONLY_MESSAGE);
    expect(screen.getByRole("button", { name: "Approve all for this run" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Reject" }));
    expect(onDecide).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({ approved: false }),
    );
  });

  it("explains the backend's refusal when it only shows on deciding", async () => {
    const refusal = new AppError("FORBIDDEN", "raw detail", { problemCode: "run.starter_only" });
    const user = userEvent.setup();
    render(
      <ApprovalRequestForm approval={APPROVAL} onDecide={vi.fn().mockRejectedValue(refusal)} />,
    );

    await user.click(screen.getByRole("button", { name: "Approve" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(APPROVAL_STARTER_ONLY_MESSAGE);
  });
});
