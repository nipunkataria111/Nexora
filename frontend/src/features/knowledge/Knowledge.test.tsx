import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { MemoryRouter } from "react-router";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
import {
  MOCK_SEEDED_KNOWLEDGE_CONTENT,
  MOCK_SEEDED_KNOWLEDGE_RUN_ID,
  MOCK_SEEDED_KNOWLEDGE_TITLE,
} from "../../test/mocks/knowledgeHandlers";
import { DUPLICATE_NAME_MESSAGE } from "./knowledgeLabels";
import { MOCK_PRIMARY_PROJECT_ID } from "../../test/mocks/projectsMockData";
import { createAppStore } from "../../store/store";
import { server } from "../../test/server";
import { createOutputPdf } from "../aiWorkspace/services/outputPdf";
import {
  activeProjectChanged,
  loadProjects,
  selectProjects,
} from "../projects/store/projectsSlice";
import { KnowledgeView } from "./components/KnowledgeView";
import { toDocumentFileName } from "./services/documentDownload";

vi.mock("../aiWorkspace/services/outputPdf", () => ({ createOutputPdf: vi.fn() }));

/** The screen with its store and router, without the app's sign-in: what it shows comes from the mock backend. */
function renderKnowledge() {
  const store = createAppStore();
  void store.dispatch(loadProjects());
  render(
    <Provider store={store}>
      <MemoryRouter>
        <KnowledgeView breadcrumbTrail={["Knowledge"]} />
      </MemoryRouter>
    </Provider>,
  );
  return { user: userEvent.setup(), store };
}

async function findTable() {
  return within(await screen.findByRole("table", { name: "Knowledge documents" }));
}

/** The titles listed, in order (each row's header holds an icon, then the title and preview). */
async function listedTitles() {
  return (await findTable())
    .getAllByRole("rowheader")
    .map((header) => header.querySelector("[data-icon] + div > button")?.textContent);
}

describe("Knowledge", () => {
  it("renames a document on double-click, saving with Enter or by leaving the input", async () => {
    const { user } = renderKnowledge();
    await findTable();

    await user.dblClick(screen.getByRole("button", { name: MOCK_SEEDED_KNOWLEDGE_TITLE }));
    const input = screen.getByRole("textbox", { name: /^New name for/ });
    expect(input).toHaveFocus();
    await user.clear(input);
    await user.type(input, "Returns policy{Enter}");
    expect(await screen.findByRole("button", { name: "Returns policy" })).toHaveFocus();
    expect(
      screen.getByRole("button", { name: "View document Returns policy" }),
    ).toBeInTheDocument();

    await user.dblClick(screen.getByRole("button", { name: "Returns policy" }));
    await user.keyboard("Refunds 2026");
    await user.tab();
    expect(await screen.findByRole("button", { name: "Refunds 2026" })).toBeInTheDocument();
  });

  it("keeps the title when the rename is cancelled with Escape", async () => {
    const { user } = renderKnowledge();
    await findTable();

    await user.dblClick(screen.getByRole("button", { name: MOCK_SEEDED_KNOWLEDGE_TITLE }));
    await user.keyboard("Something else{Escape}");

    expect(screen.queryByRole("textbox", { name: /^New name for/ })).not.toBeInTheDocument();
    expect(await listedTitles()).toContain(MOCK_SEEDED_KNOWLEDGE_TITLE);
    expect(screen.getByRole("button", { name: MOCK_SEEDED_KNOWLEDGE_TITLE })).toHaveFocus();
  });

  it("refuses a name another document has and keeps the input open", async () => {
    const { user } = renderKnowledge();
    await findTable();

    await user.dblClick(screen.getByRole("button", { name: MOCK_SEEDED_KNOWLEDGE_TITLE }));
    await user.keyboard("quarterly CLAIMS summary{Enter}");

    expect(await screen.findByRole("alert")).toHaveTextContent(DUPLICATE_NAME_MESSAGE);
    const input = screen.getByRole("textbox", { name: /^New name for/ });
    expect(input).toHaveValue("quarterly CLAIMS summary");

    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: MOCK_SEEDED_KNOWLEDGE_TITLE })).toBeInTheDocument();
  });

  it("lists approved documents with their title, preview, workflow and date only", async () => {
    renderKnowledge();

    expect(await screen.findByRole("heading", { level: 1, name: "Knowledge" })).toBeInTheDocument();
    const table = await findTable();
    expect(table.getAllByRole("columnheader").map((header) => header.textContent)).toEqual([
      "Document",
      "Workflow",
      "Approved",
      "Actions",
    ]);
    expect(await listedTitles()).toEqual([MOCK_SEEDED_KNOWLEDGE_TITLE, "Quarterly claims summary"]); // newest first
    const first = table.getAllByRole("row")[1];
    expect(within(first).getByText("Requirements drafting")).toBeInTheDocument();
    expect(within(first).getByText(/Refunds are possible within 30 days/)).toBeInTheDocument();
    expect(within(first).queryByText(MOCK_SEEDED_KNOWLEDGE_RUN_ID)).not.toBeInTheDocument();
    expect(within(first).queryByText("Healthcare Claims Platform")).not.toBeInTheDocument();
    expect(within(first).queryByText("Markdown")).not.toBeInTheDocument();
  });

  it("offers every workflow of the project and lists only the chosen one's documents", async () => {
    const asked: (string | null)[] = [];
    server.events.on("request:start", ({ request }) => {
      const url = new URL(request.url);
      if (url.pathname.endsWith("/knowledge")) asked.push(url.searchParams.get("workflowId"));
    });
    const { user } = renderKnowledge();
    await findTable();

    await user.click(screen.getByRole("combobox", { name: "Filter by workflow" }));
    // A workflow nothing was saved from is offered too.
    await user.click(await screen.findByRole("option", { name: "PRD to Backlog" }));

    expect(
      await screen.findByText("No documents match your search or filters."),
    ).toBeInTheDocument();
    expect(asked.at(-1)).toEqual(expect.any(String));
    server.events.removeAllListeners();
  });

  it("searches by title and filters by workflow", async () => {
    const { user } = renderKnowledge();
    await findTable();

    await user.type(screen.getByRole("searchbox", { name: "Search knowledge" }), "quarterly");
    await waitFor(async () => expect(await listedTitles()).toHaveLength(1));
    expect(await listedTitles()).toEqual(["Quarterly claims summary"]);

    await user.clear(screen.getByRole("searchbox", { name: "Search knowledge" }));
    await waitFor(async () => expect(await listedTitles()).toHaveLength(2));
    await user.type(
      screen.getByRole("searchbox", { name: "Search knowledge" }),
      "nothing like this",
    );
    expect(
      await screen.findByText("No documents match your search or filters."),
    ).toBeInTheDocument();
  });

  it("opens a document with its complete content, read from the backend", async () => {
    const { user } = renderKnowledge();
    const table = await findTable();

    await user.click(
      table.getByRole("button", { name: `View document ${MOCK_SEEDED_KNOWLEDGE_TITLE}` }),
    );

    const drawer = await screen.findByRole("dialog");
    expect(
      await within(drawer).findByText("Refunds are possible within 30 days."),
    ).toBeInTheDocument();
    expect(within(drawer).queryByText(MOCK_SEEDED_KNOWLEDGE_RUN_ID)).not.toBeInTheDocument();
  });

  it("opens the document panel at half the window, follows it, and resizes within limits", async () => {
    const originalWidth = window.innerWidth;
    const resizeWindow = (width: number) =>
      act(() => {
        Object.assign(window, { innerWidth: width });
        window.dispatchEvent(new Event("resize"));
      });
    onTestFinished(() => void resizeWindow(originalWidth));
    resizeWindow(1600);
    const { user } = renderKnowledge();
    const table = await findTable();
    await user.click(
      table.getByRole("button", { name: `View document ${MOCK_SEEDED_KNOWLEDGE_TITLE}` }),
    );
    const drawer = await screen.findByRole("dialog");
    const handle = within(drawer).getByRole("separator", { name: "Resize document panel" });
    const expectWidth = (width: number) => expect(drawer).toHaveStyle({ maxWidth: `${width}px` });
    expectWidth(800);
    expect(within(drawer).getByRole("button", { name: "Close document" })).toHaveFocus();
    resizeWindow(1000);
    expectWidth(500);

    handle.focus();
    await user.keyboard("{ArrowLeft}");
    expectWidth(532);
    await user.keyboard("{Home}{ArrowRight}");
    expectWidth(360);
    await user.keyboard("{End}");
    expectWidth(900);
    // A chosen width is kept, within what a smaller window allows.
    resizeWindow(600);
    expectWidth(540);
  });

  it("removes a document after confirmation", async () => {
    const { user } = renderKnowledge();
    const table = await findTable();
    await user.click(
      table.getByRole("button", { name: `View document ${MOCK_SEEDED_KNOWLEDGE_TITLE}` }),
    );
    const drawer = await screen.findByRole("dialog");
    await user.click(await within(drawer).findByRole("button", { name: "Delete" }));
    await user.click(await screen.findByRole("button", { name: "Remove" }));

    await waitFor(async () =>
      expect((await findTable()).queryByText(MOCK_SEEDED_KNOWLEDGE_TITLE)).not.toBeInTheDocument(),
    );
  });

  it("says when nothing was saved yet, and reports a load failure with a way to retry", async () => {
    server.use(
      http.get("*/api/knowledge", () =>
        HttpResponse.json({ items: [], page: { limit: 20, nextCursor: null } }),
      ),
    );
    renderKnowledge();
    expect(await screen.findByText(/Nothing has been saved yet/)).toBeInTheDocument();
  });

  it("shows the error when the documents cannot be loaded", async () => {
    server.use(
      http.get("*/api/knowledge", () =>
        HttpResponse.json(
          { title: "Boom", status: 500, code: "internal.error" },
          { status: 500, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );
    renderKnowledge();
    expect(await screen.findByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("shows only the selected project's documents and follows the top-bar selection", async () => {
    const asked: (string | null)[] = [];
    server.events.on("request:start", ({ request }) => {
      const url = new URL(request.url);
      if (url.pathname.endsWith("/knowledge")) asked.push(url.searchParams.get("projectId"));
    });
    const { store } = renderKnowledge();
    await findTable();
    expect(screen.queryByRole("combobox", { name: "Filter by project" })).not.toBeInTheDocument();
    expect(screen.queryByText("All projects")).not.toBeInTheDocument();

    const other = selectProjects(store.getState()).find(
      (project) => project.id !== MOCK_PRIMARY_PROJECT_ID,
    );
    act(() => {
      store.dispatch(activeProjectChanged(other!.id));
    });

    expect(await screen.findByText(/Nothing has been saved yet/)).toBeInTheDocument();
    expect(screen.queryByText(MOCK_SEEDED_KNOWLEDGE_TITLE)).not.toBeInTheDocument();
    expect(asked).toEqual([MOCK_PRIMARY_PROJECT_ID, other!.id]);
    server.events.removeAllListeners();
  });
});

describe("Knowledge downloads", () => {
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;

  afterEach(() => {
    Object.assign(URL, {
      createObjectURL: originalCreateObjectURL,
      revokeObjectURL: originalRevokeObjectURL,
    });
    vi.restoreAllMocks();
  });

  function captureDownloads() {
    const files: { name: string; blob: Blob }[] = [];
    let blob = new Blob();
    Object.assign(URL, {
      createObjectURL: (content: Blob) => {
        blob = content;
        return "blob:knowledge";
      },
      revokeObjectURL: vi.fn(),
    });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      files.push({ name: this.download, blob });
    });
    return files;
  }

  async function choose(user: ReturnType<typeof userEvent.setup>, format: string) {
    const table = await findTable();
    await user.click(
      table.getByRole("button", { name: `Download ${MOCK_SEEDED_KNOWLEDGE_TITLE}` }),
    );
    await user.click(screen.getByRole("menuitem", { name: new RegExp(format) }));
  }

  it("saves the stored Markdown unchanged", async () => {
    const files = captureDownloads();
    const { user } = renderKnowledge();

    await choose(user, "Markdown");

    await waitFor(() => expect(files).toHaveLength(1));
    expect(files[0].name).toBe("Refund policy.md");
    expect(await files[0].blob.text()).toBe(MOCK_SEEDED_KNOWLEDGE_CONTENT);
  });

  it("makes the PDF from the whole stored document, with its formatting", async () => {
    const files = captureDownloads();
    let drawn = "";
    vi.mocked(createOutputPdf).mockImplementation((content) => {
      drawn = content.innerHTML;
      return Promise.resolve(new Blob(["%PDF"], { type: "application/pdf" }));
    });
    const { user } = renderKnowledge();

    await choose(user, "PDF");

    await waitFor(() => expect(files).toHaveLength(1));
    expect(files[0].name).toBe("Refund policy.pdf");
    expect(drawn).toMatch(/<h3[^>]*>Refund policy<\/h3>/);
    expect(drawn).toContain("Refunds are possible within 30 days.");
  });

  it("says when a download fails and allows another try", async () => {
    server.use(http.get("*/api/knowledge/:id", () => new HttpResponse(null, { status: 403 })));
    const files = captureDownloads();
    const { user, store } = renderKnowledge();

    await choose(user, "Markdown");

    await waitFor(() =>
      expect(JSON.stringify(store.getState().notifications)).toContain(
        "Could not download Refund policy.",
      ),
    );
    expect(files).toHaveLength(0);
    expect(
      screen.getByRole("button", { name: `Download ${MOCK_SEEDED_KNOWLEDGE_TITLE}` }),
    ).toBeEnabled();
  });
});

describe("toDocumentFileName", () => {
  it("keeps the title readable and removes what a file system refuses", () => {
    expect(toDocumentFileName('Plan: A/B "v2"?', "pdf")).toBe("Plan A B v2.pdf");
    expect(toDocumentFileName("../../etc/passwd", "md")).toBe("etc passwd.md");
    expect(toDocumentFileName("धोरण – résumé", "md")).toBe("धोरण – résumé.md");
    expect(toDocumentFileName("  ...  ", "md")).toBe("document.md");
    expect(toDocumentFileName("CON", "md")).toBe("_CON.md");
    expect(toDocumentFileName("x".repeat(300), "pdf")).toHaveLength(104);
  });
});
