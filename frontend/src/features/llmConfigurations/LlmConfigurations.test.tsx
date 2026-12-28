import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { renderApp } from "../../test/renderApp";
import { server } from "../../test/server";

const AZURE_EASTUS_NAME = "Azure OpenAI (nexora-eastus.openai.azure.com)";
const BEDROCK_NAME = "AWS Bedrock (bedrock-runtime.us-east-1.amazonaws.com)";

async function findConfigurationsTable() {
  const table = await screen.findByRole("table", { name: "LLM configurations" });
  await within(table).findByText("Anthropic");
  return table;
}

describe("LLM Configuration screen", () => {
  it("lists configurations with provider and status, which stays blank until tested", async () => {
    renderApp("/llm-configuration");

    const table = await findConfigurationsTable();
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual(["Provider", "Status", "Actions"]);

    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(5); // header + 4 configurations
    expect(within(rows[1]).getByText("Azure OpenAI")).toBeInTheDocument();
    // The backend doesn't store connection health.
    expect(within(rows[1]).getByLabelText("Not tested")).toHaveTextContent("—");
    expect(
      within(rows[1]).getByRole("button", { name: `View ${AZURE_EASTUS_NAME}` }),
    ).toBeInTheDocument();
  });

  it("shows an error state with retry when the list fails to load", async () => {
    server.use(
      http.get("*/api/admin/llm-configurations", () =>
        HttpResponse.json({ message: "boom" }, { status: 500 }),
      ),
    );
    const { user } = renderApp("/llm-configuration");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side. Please try again.");
    expect(alert).not.toHaveTextContent("boom");

    server.resetHandlers();
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    await findConfigurationsTable();
  });

  it("only asks for provider, endpoint and API key, and validates before saving", async () => {
    const { user } = renderApp("/llm-configuration");
    await findConfigurationsTable();

    await user.click(screen.getByRole("button", { name: "Add LLM Configuration" }));
    const dialog = await screen.findByRole("dialog", { name: "Add LLM Configuration" });

    const providerInput = within(dialog).getByRole("textbox", { name: /Provider/ });
    expect(providerInput).toHaveValue("");
    expect(providerInput).toHaveAttribute("placeholder", "e.g. Azure OpenAI");
    expect(within(dialog).getByLabelText(/API Endpoint/)).toHaveValue("");
    expect(within(dialog).queryByLabelText(/Display name/)).not.toBeInTheDocument();
    expect(within(dialog).queryByLabelText(/Model name/)).not.toBeInTheDocument();
    expect(within(dialog).queryByLabelText(/Environment/)).not.toBeInTheDocument();

    expect(within(dialog).getByLabelText(/API Key Header/)).toHaveValue("");
    expect(within(dialog).getByLabelText(/API Key Prefix/)).toHaveAttribute("placeholder", "None");

    await user.click(within(dialog).getByRole("button", { name: "Save Configuration" }));
    expect(await within(dialog).findByText("Enter a name for this configuration.")).toBeVisible();
    expect(within(dialog).getByText("Enter the provider.")).toBeInTheDocument();
    expect(within(dialog).getByText("Enter the API endpoint.")).toBeInTheDocument();
    expect(within(dialog).getByText("Enter the API key.")).toBeInTheDocument();
    expect(providerInput).toHaveAttribute("aria-invalid", "true");
    expect(within(dialog).getByLabelText(/API key/)).toHaveAttribute("aria-invalid", "true");
  });

  it("adds a configuration, always sending modelsPath, and shows it in the table", async () => {
    const sentBodies: unknown[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "POST" && request.url.endsWith("/admin/llm-configurations")) {
        sentBodies.push(await request.clone().json());
      }
    });
    const { user } = renderApp("/llm-configuration");
    const table = await findConfigurationsTable();

    await user.click(screen.getByRole("button", { name: "Add LLM Configuration" }));
    const dialog = await screen.findByRole("dialog", { name: "Add LLM Configuration" });
    await user.type(within(dialog).getByLabelText(/^Name/), "Claude internal");
    await user.type(within(dialog).getByLabelText(/Provider/), "Anthropic");
    await user.type(within(dialog).getByLabelText(/API Key Header/), "x-api-key");
    await user.type(
      within(dialog).getByLabelText(/API Endpoint/),
      "https://claude.internal.example.com",
    );
    await user.type(within(dialog).getByLabelText(/API key/), "sk-test-123456");
    await user.click(within(dialog).getByRole("button", { name: "Save Configuration" }));

    expect(await screen.findByText("LLM configuration added.")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(
      within(table).getByRole("button", { name: "View Anthropic (claude.internal.example.com)" }),
    ).toBeInTheDocument();
    expect(sentBodies).toEqual([
      {
        name: "Claude internal",
        providerName: "Anthropic",
        baseUrl: "https://claude.internal.example.com",
        apiKey: "sk-test-123456",
        apiKeyHeader: "x-api-key",
        apiKeyPrefix: "",
        modelsPath: "models",
      },
    ]);
    server.events.removeAllListeners();
  });

  it("edits a configuration with its name, header and prefix pre-filled", async () => {
    const sentBodies: unknown[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "PUT") sentBodies.push(await request.clone().json());
    });
    const { user } = renderApp("/llm-configuration");
    const table = await findConfigurationsTable();

    await user.click(within(table).getByRole("button", { name: `Edit ${BEDROCK_NAME}` }));
    // The loading dialog is replaced by the form once the configuration arrives.
    expect(await screen.findByLabelText(/^Name/)).toHaveValue("AWS Bedrock");
    const dialog = screen.getByRole("dialog", { name: "Edit LLM Configuration" });
    expect(within(dialog).getByLabelText(/API Key Prefix/)).toHaveValue("");
    await user.type(within(dialog).getByLabelText(/API Key Prefix/), "Bearer");
    await user.click(within(dialog).getByRole("button", { name: "Save Configuration" }));

    expect(await screen.findByText("LLM configuration updated.")).toBeInTheDocument();
    expect(sentBodies).toEqual([
      expect.objectContaining({
        name: "AWS Bedrock",
        apiKeyPrefix: "Bearer",
        apiKeyHeader: null,
        modelsPath: "models",
      }),
    ]);
    // A blank API key keeps the stored one.
    expect(sentBodies[0]).not.toHaveProperty("apiKey");
    server.events.removeAllListeners();
  });

  it("maps backend validation errors onto the matching field", async () => {
    server.use(
      http.post("*/api/admin/llm-configurations", () =>
        HttpResponse.json(
          {
            title: "One or more validation errors occurred.",
            status: 400,
            errors: { BaseUrl: ["This endpoint is not reachable."] },
          },
          { status: 400 },
        ),
      ),
    );
    const { user } = renderApp("/llm-configuration");
    await findConfigurationsTable();

    await user.click(screen.getByRole("button", { name: "Add LLM Configuration" }));
    const dialog = await screen.findByRole("dialog", { name: "Add LLM Configuration" });
    await user.type(within(dialog).getByLabelText(/^Name/), "OpenAI");
    await user.type(within(dialog).getByLabelText(/Provider/), "OpenAI");
    await user.type(within(dialog).getByLabelText(/API Endpoint/), "https://api.openai.com/v1");
    await user.type(within(dialog).getByLabelText(/API key/), "sk-test-123456");
    await user.click(within(dialog).getByRole("button", { name: "Save Configuration" }));

    expect(await within(dialog).findByText("This endpoint is not reachable.")).toBeInTheDocument();
    expect(within(dialog).getByLabelText(/API Endpoint/)).toHaveAttribute("aria-invalid", "true");
  });

  it("opens the detail drawer, and a connection test fills in the status", async () => {
    const { user, router } = renderApp("/llm-configuration");
    await findConfigurationsTable();

    await user.click(screen.getByRole("button", { name: `View ${AZURE_EASTUS_NAME}` }));
    const drawer = await screen.findByRole("dialog", { name: "Azure OpenAI" });

    expect(router.state.location.search).toBe("?view=3f1c2a10-0000-4000-8000-000000000001");
    const terms = (await within(drawer).findAllByRole("term")).map((term) => term.textContent);
    expect(terms).toEqual([
      "Status",
      "Endpoint",
      "Name",
      "API key header",
      "API key prefix",
      "API key",
    ]);
    expect(within(drawer).getByText("••••••••••••")).toBeInTheDocument();
    expect(within(drawer).getByText("https://nexora-eastus.openai.azure.com")).toBeInTheDocument();

    await user.click(within(drawer).getByRole("button", { name: "Test connection" }));
    expect(await screen.findByText("Connection test passed.")).toBeInTheDocument();
    expect(within(drawer).getAllByText("Connected").length).toBeGreaterThan(0);

    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(router.state.location.search).toBe("");
  });

  it("deletes a configuration only after confirmation", async () => {
    const { user } = renderApp("/llm-configuration");
    const table = await findConfigurationsTable();

    await user.click(within(table).getByRole("button", { name: `Delete ${BEDROCK_NAME}` }));
    const confirmDialog = await screen.findByRole("dialog", { name: "Delete LLM configuration?" });
    await user.click(within(confirmDialog).getByRole("button", { name: "Cancel" }));
    expect(within(table).getByText("AWS Bedrock")).toBeInTheDocument();

    await user.click(within(table).getByRole("button", { name: `Delete ${BEDROCK_NAME}` }));
    const secondConfirmDialog = await screen.findByRole("dialog", {
      name: "Delete LLM configuration?",
    });
    await user.click(within(secondConfirmDialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(within(table).queryByText("AWS Bedrock")).not.toBeInTheDocument());
    expect(screen.getByText(`${BEDROCK_NAME} was deleted.`)).toBeInTheDocument();
  });

  it("surfaces a friendly message when the user lacks permission to delete", async () => {
    server.use(
      http.delete("*/api/admin/llm-configurations/:configurationId", () =>
        HttpResponse.json(
          { title: "Administrator permission is required.", status: 403, code: "admin.required" },
          { status: 403 },
        ),
      ),
    );
    const { user } = renderApp("/llm-configuration");
    const table = await findConfigurationsTable();

    await user.click(within(table).getByRole("button", { name: `Delete ${BEDROCK_NAME}` }));
    const confirmDialog = await screen.findByRole("dialog", { name: "Delete LLM configuration?" });
    await user.click(within(confirmDialog).getByRole("button", { name: "Delete" }));

    expect(await screen.findByText("Administrator permission is required.")).toBeInTheDocument();
    expect(within(table).getByText("AWS Bedrock")).toBeInTheDocument();
  });
});
