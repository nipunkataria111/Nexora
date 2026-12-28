import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { NO_APPROVALS } from "../../approvals/runApprovals";
import { NO_INPUT_REQUESTS } from "../../humanInput/runInputRequests";
import type { RunView } from "../../runView/runViewTypes";
import { ExecutionCard } from "./ExecutionCard";

function buildRun(
  phase: RunView["phase"],
  statuses: RunView["steps"][number]["status"][],
): RunView {
  const steps = statuses.map((status, index) => ({
    id: `s${index}`,
    label: `Task ${index + 1}`,
    agents: [{ id: `a${index}`, name: `Agent ${index + 1}`, description: "" }],
    status,
    durationMs: null,
    startedAtMs: null,
    summary: null,
  }));
  return {
    runId: "run-1",
    displayId: "EX-RUN1",
    workflowName: "Any workflow",
    workflowVersion: 3,
    phase,
    isCancelling: false,
    sourceDocuments: [],
    stepsSource: "loaded",
    startedAtMs: null,
    endedAtMs: null,
    steps,
    completedCount: statuses.filter((status) => status === "completed").length,
    currentStep: null,
    approvals: NO_APPROVALS,
    inputs: NO_INPUT_REQUESTS,
  };
}

function renderCard(run: RunView) {
  return render(<ExecutionCard run={run} events={[]} request="" responses={[]} />);
}

describe("ExecutionCard", () => {
  it("heads the card with the workflow and its version, and summarises status and steps", () => {
    renderCard(buildRun("running", ["completed", "running", "queued"]));

    expect(screen.getByText("Any workflow · v3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Running · 1 of 3 steps/ })).toBeInTheDocument();
  });

  it("is open while the run works, listing each step with pending ones neutral", () => {
    renderCard(buildRun("running", ["completed", "running", "queued"]));

    expect(screen.getByRole("button", { name: /Hide/ })).toHaveAttribute("aria-expanded", "true");
    const steps = screen.getByRole("list", { name: "Workflow steps" });
    expect(steps.querySelectorAll("li")).toHaveLength(3);
    expect(screen.getByText("Pending")).toBeInTheDocument();
  });

  it("closes by itself once the run is over, and opens again on Show details", async () => {
    const user = userEvent.setup();
    const { rerender } = renderCard(buildRun("running", ["running"]));
    expect(screen.getByRole("button", { name: /Hide/ })).toBeInTheDocument();

    rerender(
      <ExecutionCard
        run={buildRun("completed", ["completed"])}
        events={[]}
        request=""
        responses={[]}
      />,
    );
    const toggle = screen.getByRole("button", { name: /Show details/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("list", { name: "Workflow steps" })).not.toBeInTheDocument();

    await user.click(toggle);
    expect(screen.getByRole("list", { name: "Workflow steps" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: /Hide/ }));
    expect(screen.queryByRole("list", { name: "Workflow steps" })).not.toBeInTheDocument();
  });

  it("keeps a card the person opened or closed as it is when the run ends", async () => {
    const user = userEvent.setup();
    const { rerender } = renderCard(buildRun("running", ["running"]));
    await user.click(screen.getByRole("button", { name: /Hide/ }));
    rerender(
      <ExecutionCard
        run={buildRun("completed", ["completed"])}
        events={[]}
        request=""
        responses={[]}
      />,
    );
    expect(screen.getByRole("button", { name: /Show details/ })).toBeInTheDocument();

    // Opened by hand while it is over, it stays open for the rest of the conversation.
    await user.click(screen.getByRole("button", { name: /Show details/ }));
    rerender(
      <ExecutionCard
        run={buildRun("completed", ["completed"])}
        events={[]}
        request=""
        responses={[]}
      />,
    );
    expect(screen.getByRole("button", { name: /Hide/ })).toBeInTheDocument();
  });
});
