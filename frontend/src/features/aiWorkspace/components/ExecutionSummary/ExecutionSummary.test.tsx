import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { RunSummaryView } from "../../hooks/useRunSummary";
import { RUN_SUMMARY_PENDING, RUN_SUMMARY_UNAVAILABLE } from "../../thread/workspaceCopy";
import { ExecutionSummary } from "./ExecutionSummary";

const useRunSummary = vi.hoisted(() => vi.fn());
vi.mock("../../hooks/useRunSummary", () => ({ useRunSummary }));
vi.mock("../../../../store/hooks", () => ({ useAppSelector: () => "project-1" }));

function show(view: RunSummaryView) {
  useRunSummary.mockReturnValue(view);
  return render(<ExecutionSummary runId="run-1" />);
}

beforeEach(() => useRunSummary.mockReset());

describe("ExecutionSummary", () => {
  it("shows the written summary as formatted text, read for this run in the active project", () => {
    show({ status: "ready", text: "You compared three suppliers.\n\n- Supplier B is cheapest" });

    expect(screen.getByText("You compared three suppliers.")).toBeInTheDocument();
    expect(screen.getByRole("listitem")).toHaveTextContent("Supplier B is cheapest");
    expect(useRunSummary).toHaveBeenCalledWith("project-1", "run-1");
  });

  it("says a summary is being written, politely, while it is", () => {
    show({ status: "pending", text: null });

    expect(screen.getByRole("status")).toHaveTextContent(RUN_SUMMARY_PENDING);
  });

  it("says when a summary could not be written, and shows no text in its place", () => {
    const { container } = show({ status: "unavailable", text: null });

    expect(screen.getByText(RUN_SUMMARY_UNAVAILABLE)).toBeInTheDocument();
    expect(container).toHaveTextContent(RUN_SUMMARY_UNAVAILABLE);
  });

  it("shows nothing for a run that has no summary, or while it is being looked up", () => {
    expect(show({ status: "none", text: null }).container).toBeEmptyDOMElement();
    expect(show({ status: "loading", text: null }).container).toBeEmptyDOMElement();
  });
});
