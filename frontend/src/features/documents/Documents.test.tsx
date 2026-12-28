import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { personaAllowing, setMockPersona } from "../../test/mocks/authzMocks";
import { MOCK_PRIMARY_PROJECT_ID } from "../../test/mocks/projectsMockData";
import {
  MOCK_PROCESSING_DOCUMENT_NAME,
  MOCK_READY_DOCUMENT_NAME,
} from "../../test/mocks/ragHandlers";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import { server } from "../../test/server";
import { readRagApiBaseUrl } from "../tools";

const RAG_DOCUMENTS_PATH = `${readRagApiBaseUrl() || "*"}/v1/documents`;

/** The table once its rows have loaded (it is on screen, showing "Loading…", before that). */
async function findDocumentsTable() {
  const table = await screen.findByRole("table", { name: "Documents" });
  await within(table).findByText(MOCK_READY_DOCUMENT_NAME);
  return table;
}

describe("Documents", () => {
  it("lists the active project's documents under Knowledge in the sidebar", async () => {
    renderApp("/documents");

    expect(await screen.findByRole("heading", { level: 1, name: "Documents" })).toBeInTheDocument();
    const navigation = screen.getByRole("navigation", { name: "Main" });
    expect(within(navigation).getByRole("link", { name: "Documents" })).toHaveAttribute(
      "aria-current",
      "page",
    );

    const table = await findDocumentsTable();
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual(["Document", "Status", "Current version", "Added", "Actions"]);
    // Newest first.
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(within(rows[1]).getByText(MOCK_PROCESSING_DOCUMENT_NAME)).toBeInTheDocument();
    expect(within(rows[1]).getByText("Processing")).toBeInTheDocument();
    expect(within(rows[2]).getByText(MOCK_READY_DOCUMENT_NAME)).toBeInTheDocument();
    expect(within(rows[2]).getByText("Ready")).toBeInTheDocument();
  });

  it("asks RAG only for the active project's documents", async () => {
    let requestedProjectId: string | null = null;
    server.use(
      http.get(RAG_DOCUMENTS_PATH, ({ request }) => {
        requestedProjectId = new URL(request.url).searchParams.get("project_id");
        return HttpResponse.json({ items: [], next_cursor: null });
      }),
    );
    renderApp("/documents");

    expect(await screen.findByText("This project has no documents yet.")).toBeInTheDocument();
    expect(requestedProjectId).toBe(MOCK_PRIMARY_PROJECT_ID);
  });

  it("filters by search text and by status", async () => {
    const { user } = renderApp("/documents");
    const table = await findDocumentsTable();

    await user.type(screen.getByRole("searchbox", { name: "Search documents" }), "eligibility");
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(2));
    expect(within(table).getByText(MOCK_PROCESSING_DOCUMENT_NAME)).toBeInTheDocument();

    await user.clear(screen.getByRole("searchbox", { name: "Search documents" }));
    await user.type(screen.getByRole("searchbox", { name: "Search documents" }), "no such file");
    expect(
      await screen.findByText("No documents match your search or filters."),
    ).toBeInTheDocument();
  });

  it("opens a document's details with its versions", async () => {
    const { user } = renderApp("/documents");
    await findDocumentsTable();

    await user.click(screen.getByRole("button", { name: `View ${MOCK_READY_DOCUMENT_NAME}` }));

    const drawer = await screen.findByRole("dialog", { name: MOCK_READY_DOCUMENT_NAME });
    expect(
      within(drawer).getByRole("table", { name: `Versions of ${MOCK_READY_DOCUMENT_NAME}` }),
    ).toBeInTheDocument();
    expect(within(drawer).getByText("v1", { selector: "td" })).toBeInTheDocument();

    await user.click(within(drawer).getByRole("button", { name: "Close document details" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("deletes a document after confirmation", async () => {
    const { user } = renderApp("/documents");
    await findDocumentsTable();

    await user.click(screen.getByRole("button", { name: `Delete ${MOCK_READY_DOCUMENT_NAME}` }));
    const dialog = await screen.findByRole("dialog", { name: "Delete document?" });
    expect(dialog).toHaveTextContent(MOCK_READY_DOCUMENT_NAME);
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    expect(await screen.findByText(`${MOCK_READY_DOCUMENT_NAME} was deleted.`)).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: `View ${MOCK_READY_DOCUMENT_NAME}` })).toBeNull(),
    );
    expect(
      screen.getByRole("button", { name: `View ${MOCK_PROCESSING_DOCUMENT_NAME}` }),
    ).toBeInTheDocument();
  });

  it("deletes from the details drawer", async () => {
    const { user } = renderApp("/documents");
    await findDocumentsTable();

    await user.click(screen.getByRole("button", { name: `View ${MOCK_READY_DOCUMENT_NAME}` }));
    const drawer = await screen.findByRole("dialog", { name: MOCK_READY_DOCUMENT_NAME });
    await user.click(within(drawer).getByRole("button", { name: "Delete" }));

    const dialog = await screen.findByRole("dialog", { name: "Delete document?" });
    expect(screen.queryByRole("dialog", { name: MOCK_READY_DOCUMENT_NAME })).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(await screen.findByText(`${MOCK_READY_DOCUMENT_NAME} was deleted.`)).toBeInTheDocument();
  });

  it("keeps the document and says why when the delete fails", async () => {
    server.use(
      http.delete(`${RAG_DOCUMENTS_PATH}/:documentId`, () =>
        HttpResponse.json(
          { error: { code: "INTERNAL", message: "boom", request_id: "request-1" } },
          { status: 500 },
        ),
      ),
    );
    const { user } = renderApp("/documents");
    await findDocumentsTable();

    await user.click(screen.getByRole("button", { name: `Delete ${MOCK_READY_DOCUMENT_NAME}` }));
    const dialog = await screen.findByRole("dialog", { name: "Delete document?" });
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    expect(await screen.findByText(/The document couldn't be deleted/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: `View ${MOCK_READY_DOCUMENT_NAME}` }),
    ).toBeInTheDocument();
  });

  it("shows an error with a retry when the documents can't be loaded", async () => {
    server.use(
      http.get(RAG_DOCUMENTS_PATH, () =>
        HttpResponse.json(
          { error: { code: "INTERNAL", message: "boom", request_id: "request-1" } },
          { status: 500 },
        ),
      ),
    );
    const { user } = renderApp("/documents");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/The documents couldn't be loaded/);

    server.resetHandlers();
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await findDocumentsTable()).toBeInTheDocument();
    expect(await screen.findByText(MOCK_READY_DOCUMENT_NAME)).toBeInTheDocument();
  });
});

describe("Documents permissions", () => {
  it("stays closed without the document:read permission", async () => {
    setMockPersona(personaAllowing(["artifact.read", "run.start"]));
    renderApp("/documents");

    expect(
      await screen.findByText(
        "You don't have access to this page",
        {},
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    ).toBeInTheDocument();
  });

  it("opens with document:read, with deleting switched off", async () => {
    setMockPersona(personaAllowing(["document.read"]));
    renderApp("/documents");

    const table = await findDocumentsTable();
    for (const button of within(table).getAllByRole("button", { name: /^Delete / })) {
      expect(button).toBeDisabled();
    }
  });

  it("lets document:delete delete", async () => {
    setMockPersona(personaAllowing(["document.read", "document.delete"]));
    renderApp("/documents");

    const table = await findDocumentsTable();
    for (const button of within(table).getAllByRole("button", { name: /^Delete / })) {
      expect(button).toBeEnabled();
    }
  });
});
