import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  MOCK_COMPLETED_RUN_ID,
  MOCK_FAILED_RUN_ID,
  MOCK_HISTORY_WORKFLOW_ID,
} from "../../test/mocks/historyMockData";
import { renderApp } from "../../test/renderApp";
import { createOutputPdf } from "../aiWorkspace/services/outputPdf";

vi.mock("../aiWorkspace/services/outputPdf", () => ({
  createOutputPdf: vi.fn(),
  PDF_FILE_NAME: "workflow-output.pdf",
}));

afterEach(() => {
  vi.restoreAllMocks();
});

/** Records the name and content of every file handed to the browser. */
function captureDownloads() {
  const createObjectURL = vi.fn<(content: Blob) => string>(() => "blob:output");
  Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() });
  const fileNames: string[] = [];
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    fileNames.push(this.download);
  });
  return { fileNames, createObjectURL };
}

async function openRunOutput(runId: string) {
  const app = renderApp(`/history?workflow=${MOCK_HISTORY_WORKFLOW_ID}&run=${runId}`);
  const output = await screen.findByRole("region", { name: "Run output" });
  return { ...app, output: within(output) };
}

describe("History run output download", () => {
  it("downloads the run output as a file of its own format", async () => {
    const { fileNames, createObjectURL } = captureDownloads();
    const { user, output } = await openRunOutput(MOCK_COMPLETED_RUN_ID);

    await user.click(output.getByRole("button", { name: "Download" }));
    await user.click(output.getByRole("menuitem", { name: /Markdown|JSON|Plain text/ }));

    expect(fileNames).toHaveLength(1);
    expect(fileNames[0]).toMatch(/^workflow-output\.(md|json|txt)$/);
    expect(await createObjectURL.mock.calls[0][0].text()).toContain(
      "As a claimant I can upload a claim",
    );
  });

  it("downloads a PDF of the output as shown, without the rest of the run's details", async () => {
    vi.mocked(createOutputPdf).mockResolvedValue(new Blob(["%PDF"], { type: "application/pdf" }));
    const { fileNames } = captureDownloads();
    const { user, output } = await openRunOutput(MOCK_COMPLETED_RUN_ID);

    await user.click(output.getByRole("button", { name: "Download" }));
    await user.click(output.getByRole("menuitem", { name: /PDF/ }));

    await waitFor(() => expect(fileNames).toEqual(["workflow-output.pdf"]));
    const printedContent = vi.mocked(createOutputPdf).mock.calls[0][0];
    expect(printedContent).toHaveTextContent("As a claimant I can upload a claim");
    expect(printedContent).not.toHaveTextContent("Run output");
    expect(printedContent).not.toHaveTextContent("backlog.csv");
  });

  it("says so when the PDF could not be made", async () => {
    vi.mocked(createOutputPdf).mockRejectedValue(new Error("canvas too large"));
    const reported = vi.spyOn(console, "error").mockImplementation(() => {});
    const { user, output } = await openRunOutput(MOCK_COMPLETED_RUN_ID);

    await user.click(output.getByRole("button", { name: "Download" }));
    await user.click(output.getByRole("menuitem", { name: /PDF/ }));

    expect(await output.findByRole("alert")).toHaveTextContent("Couldn't create the PDF");
    expect(reported).toHaveBeenCalledWith(expect.stringContaining("UNKNOWN_ERROR"), {
      action: "workflowOutput/downloadPdf",
    });
    expect(output.getByRole("button", { name: "Download" })).toBeEnabled();
  });

  it("closes only the download menu on Escape, then the dialog on the next one", async () => {
    const { user, output } = await openRunOutput(MOCK_COMPLETED_RUN_ID);

    await user.click(output.getByRole("button", { name: "Download" }));
    await user.keyboard("{Escape}");

    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Run details" })).toBeInTheDocument();
    expect(output.getByRole("button", { name: "Download" })).toHaveFocus();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("offers no download for a run that produced no output", async () => {
    const { output } = await openRunOutput(MOCK_FAILED_RUN_ID);

    expect(output.getByText("No output was recorded for this run.")).toBeInTheDocument();
    expect(output.queryByRole("button", { name: "Download" })).not.toBeInTheDocument();
  });
});
