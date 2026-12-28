import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createOutputPdf } from "../../services/outputPdf";
import { WorkflowOutput } from "./WorkflowOutput";

vi.mock("../../services/outputPdf", () => ({
  createOutputPdf: vi.fn(),
  PDF_FILE_NAME: "workflow-output.pdf",
}));

const TABLE_MARKDOWN = "| Name | Score |\n| --- | --- |\n| Alpha | 10 |\n| Beta | 20 |";

afterEach(() => {
  vi.restoreAllMocks();
  // Tests that stub layout define it on the prototype; it is removed here.
  Reflect.deleteProperty(HTMLElement.prototype, "scrollHeight");
  Reflect.deleteProperty(HTMLElement.prototype, "clientHeight");
});

/** Call after `userEvent.setup()`, which installs a clipboard of its own. */
function stubClipboard(writeText: (text: string) => Promise<void>) {
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
}

const FOLDED_HEIGHT = 480;

/**
 * Layout is not computed in jsdom, so this stands in for it: content is `contentHeight` tall, and
 * only a box that is folded (capped by its max-height) is shorter than its content.
 */
function stubContentHeight(contentHeight: number) {
  Object.defineProperty(HTMLElement.prototype, "scrollHeight", {
    configurable: true,
    get: () => contentHeight,
  });
  Object.defineProperty(HTMLElement.prototype, "clientHeight", {
    configurable: true,
    get(this: HTMLElement) {
      return this.classList.contains("collapsed")
        ? Math.min(FOLDED_HEIGHT, contentHeight)
        : contentHeight;
    },
  });
}

describe("WorkflowOutput rendering", () => {
  it("renders Markdown structure instead of its syntax", () => {
    const { container } = render(
      <WorkflowOutput
        text={[
          "# Report",
          "## Findings",
          "Some **bold** and *italic* and `code` text with a [link](https://example.com).",
          "- first",
          "- second",
          "1. one",
          "2. two",
          "> quoted",
          TABLE_MARKDOWN,
        ].join("\n\n")}
      />,
    );

    expect(screen.getByRole("heading", { name: "Report", level: 3 })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Findings", level: 4 })).toBeInTheDocument();
    expect(screen.getByText("bold").tagName).toBe("STRONG");
    expect(screen.getByText("italic").tagName).toBe("EM");
    expect(screen.getByText("code").tagName).toBe("CODE");
    expect(screen.getAllByRole("list")).toHaveLength(2);
    expect(screen.getAllByRole("listitem")).toHaveLength(4);
    expect(container.querySelector("blockquote")).toHaveTextContent("quoted");
    expect(container).not.toHaveTextContent("##");
    expect(container).not.toHaveTextContent("**");
  });

  it("renders a table with its header and cells", () => {
    render(<WorkflowOutput text={TABLE_MARKDOWN} />);

    const table = screen.getByRole("table");
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual(["Name", "Score"]);
    expect(within(table).getByRole("cell", { name: "Beta" })).toBeInTheDocument();
    // A wide table scrolls on its own and can be scrolled from the keyboard.
    expect(screen.getByRole("region", { name: "Table" })).toHaveAttribute("tabindex", "0");
  });

  it("opens links in a new tab without giving the page to the target", () => {
    render(<WorkflowOutput text="See [the docs](https://example.com/docs)." />);

    const link = screen.getByRole("link", { name: "the docs" });
    expect(link).toHaveAttribute("href", "https://example.com/docs");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("does not link to script addresses", () => {
    render(<WorkflowOutput text="Click [here](javascript:alert(1)) now." />);

    const link = screen.queryByRole("link", { name: "here" });
    expect(link?.getAttribute("href") ?? "").not.toContain("javascript:");
  });

  it("shows raw HTML as text and never creates its elements", () => {
    const { container } = render(
      <WorkflowOutput
        text={'# Title\n\n<script>alert(1)</script><img src="x" onerror="alert(1)">'}
      />,
    );

    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("[onerror]")).toBeNull();
  });

  it("does not load images the output points at, and shows what they describe", () => {
    const { container } = render(
      <WorkflowOutput text="# Chart\n\n![Revenue by quarter](https://example.com/x.png)" />,
    );

    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText("Revenue by quarter")).toBeInTheDocument();
  });

  it("renders a fenced block as code with its language", () => {
    render(<WorkflowOutput text={"Run this:\n\n```sh\nnpm test\n```"} />);

    expect(screen.getByText("sh")).toBeInTheDocument();
    expect(screen.getByText("npm test").tagName).toBe("CODE");
  });

  it("lays out a JSON response as formatted code", () => {
    render(<WorkflowOutput text='{"status":"ok","count":2}' />);

    expect(screen.getByText("json")).toBeInTheDocument();
    const code = screen.getByText(/"status": "ok"/);
    expect(code.tagName).toBe("CODE");
    expect(code.textContent).toBe('{\n  "status": "ok",\n  "count": 2\n}');
  });

  it("keeps plain text exactly as written, including characters Markdown would change", () => {
    const text = "Step_one and step_two\nscore: 3 * 4 = 12\n\nDone.";
    const { container } = render(<WorkflowOutput text={text} />);

    expect(container.querySelectorAll("p")).toHaveLength(1);
    expect(container.querySelector("p")?.textContent).toBe(text);
  });

  it("renders an error tone without actions", () => {
    render(<WorkflowOutput text="The workflow failed." tone="error" />);

    expect(screen.getByText("The workflow failed.")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Output actions" })).not.toBeInTheDocument();
  });
});

describe("WorkflowOutput actions", () => {
  it("offers Copy and Download only when asked", () => {
    const { rerender } = render(<WorkflowOutput text="# Result" />);
    expect(screen.queryByRole("button", { name: "Download" })).not.toBeInTheDocument();

    rerender(<WorkflowOutput text="# Result" isResult />);
    const actions = within(screen.getByRole("group", { name: "Output actions" }));
    expect(actions.getByRole("button", { name: "Copy" })).toBeEnabled();
    expect(actions.getByRole("button", { name: "Download" })).toBeEnabled();
  });

  it.each([
    ["# Result\n\n- item", "Markdown"],
    ['{"a":1}', "JSON"],
    ["Just a sentence.", "Plain text"],
  ])("does not label a result card with its format: %j is not tagged %s", (text, formatLabel) => {
    render(<WorkflowOutput text={text} isResult />);

    const card = within(screen.getByRole("region", { name: "Workflow output" }));
    expect(card.queryByText(formatLabel)).not.toBeInTheDocument();
  });

  it("shows a notice as a plain message, not as a result card", () => {
    render(<WorkflowOutput text="Pick a task to continue." />);

    expect(screen.queryByRole("region", { name: "Workflow output" })).not.toBeInTheDocument();
  });

  it("copies the original text, not the rendered text, and confirms it", async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>().mockResolvedValue(undefined);
    const user = userEvent.setup();
    stubClipboard(writeText);
    render(<WorkflowOutput text={"# Result\n\n- **a**"} isResult />);

    await user.click(screen.getByRole("button", { name: "Copy" }));

    expect(writeText).toHaveBeenCalledWith("# Result\n\n- **a**");
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Copied to clipboard.");
  });

  it("tells the user when the clipboard is not available", async () => {
    const user = userEvent.setup();
    stubClipboard(() => Promise.reject(new Error("denied")));
    render(<WorkflowOutput text="Plain answer" isResult />);

    await user.click(screen.getByRole("button", { name: "Copy" }));

    expect(await screen.findByRole("button", { name: "Copy failed" })).toBeInTheDocument();
  });

  it("copies just a code block from its own Copy button", async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>().mockResolvedValue(undefined);
    const user = userEvent.setup();
    stubClipboard(writeText);
    render(<WorkflowOutput text={"Intro\n\n```sh\nnpm test\n```"} />);

    await user.click(screen.getByRole("button", { name: "Copy" }));

    expect(writeText).toHaveBeenCalledWith("npm test");
  });

  it("downloads the output as a file whose type matches its content", async () => {
    const createObjectURL = vi.fn<(content: Blob) => string>(() => "blob:output");
    Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() });
    const savedAs: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      savedAs.push(this.download);
    });
    const user = userEvent.setup();
    render(<WorkflowOutput text={"# Result\n\n- item"} isResult />);

    await user.click(screen.getByRole("button", { name: "Download" }));
    await user.click(screen.getByRole("menuitem", { name: /Markdown/ }));

    expect(savedAs).toEqual(["workflow-output.md"]);
    const savedFile = createObjectURL.mock.calls[0][0];
    expect(savedFile.type).toBe("text/markdown;charset=utf-8");
    expect(await savedFile.text()).toBe("# Result\n\n- item");
  });

  it("offers the PDF and the output's own format under Download", async () => {
    const user = userEvent.setup();
    render(<WorkflowOutput text='{"a":1}' isResult />);

    await user.click(screen.getByRole("button", { name: "Download" }));

    const menu = within(screen.getByRole("menu", { name: "Download as" }));
    expect(menu.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "PDF.pdf",
      "JSON.json",
    ]);
  });

  it("saves a PDF of what is on screen with one click on PDF", async () => {
    vi.mocked(createOutputPdf).mockResolvedValue(new Blob(["%PDF"], { type: "application/pdf" }));
    const createObjectURL = vi.fn<(content: Blob) => string>(() => "blob:pdf");
    Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() });
    const savedAs: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      savedAs.push(this.download);
    });
    const user = userEvent.setup();
    render(<WorkflowOutput text={"# Result\n\n- item"} isResult />);

    await user.click(screen.getByRole("button", { name: "Download" }));
    await user.click(screen.getByRole("menuitem", { name: /PDF/ }));

    await waitFor(() => expect(savedAs).toEqual(["workflow-output.pdf"]));
    const printedContent = vi.mocked(createOutputPdf).mock.calls[0][0];
    expect(printedContent).toHaveTextContent("Result");
    expect(printedContent).toHaveTextContent("item");
    expect(createObjectURL.mock.calls[0][0].type).toBe("application/pdf");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("says so when the PDF could not be made", async () => {
    vi.mocked(createOutputPdf).mockRejectedValue(new Error("canvas too large"));
    const user = userEvent.setup();
    render(<WorkflowOutput text="# Result" isResult />);

    await user.click(screen.getByRole("button", { name: "Download" }));
    await user.click(screen.getByRole("menuitem", { name: /PDF/ }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't create the PDF");
    expect(screen.getByRole("button", { name: "Download" })).toBeEnabled();
  });

  it("works the Download menu from the keyboard", async () => {
    const user = userEvent.setup();
    render(<WorkflowOutput text="# Result" isResult />);

    screen.getByRole("button", { name: "Download" }).focus();
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("menuitem", { name: /PDF/ })).toHaveFocus();

    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("menuitem", { name: /Markdown/ })).toHaveFocus();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Download" })).toHaveFocus();
  });
});

describe("WorkflowOutput folding", () => {
  it("shows a short result in full, with nothing to open", () => {
    stubContentHeight(300);
    render(<WorkflowOutput text={"# Result\n\n- item"} isResult />);

    expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
  });

  it("folds a long result until the person asks for the rest", async () => {
    stubContentHeight(2000);
    const user = userEvent.setup();
    render(<WorkflowOutput text={"# Result\n\n- item"} isResult />);

    const toggle = screen.getByRole("button", { name: "Show more" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    await user.click(toggle);
    expect(screen.getByRole("button", { name: "Show less" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );

    await user.click(screen.getByRole("button", { name: "Show less" }));
    expect(screen.getByRole("button", { name: "Show more" })).toBeInTheDocument();
  });

  it("opens the rest when focus moves into the folded part", async () => {
    stubContentHeight(2000);
    render(<WorkflowOutput text="See [the docs](https://example.com)." isResult />);

    act(() => screen.getByRole("link", { name: "the docs" }).focus());

    expect(await screen.findByRole("button", { name: "Show less" })).toBeInTheDocument();
  });

  it("does not fold a notice or an error", () => {
    stubContentHeight(2000);
    render(<WorkflowOutput text="A very long notice." />);

    expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
  });

  it("still saves the whole output as a PDF while it is folded", async () => {
    stubContentHeight(2000);
    const user = userEvent.setup();
    render(<WorkflowOutput text={"# Result\n\n- hidden below the fold"} isResult />);

    await user.click(screen.getByRole("button", { name: "Download" }));
    await user.click(screen.getByRole("menuitem", { name: /PDF/ }));

    expect(vi.mocked(createOutputPdf).mock.calls[0][0]).toHaveTextContent("hidden below the fold");
  });
});
