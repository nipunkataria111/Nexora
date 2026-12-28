import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { chooseOption, readOptionLabels } from "../../test/chooseOption";
import {
  mockCatalogTool,
  mockDefinition,
  receivedCredentials,
  seedMockIntegration,
} from "../../test/mocks/integrationsHandlers";
import { externalNavigation } from "./externalNavigation";
import { MOCK_PRIMARY_PROJECT_ID } from "../../test/mocks/projectsMockData";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import { administratorPersona, personaAllowing, setMockPersona } from "../../test/mocks/authzMocks";
import { server } from "../../test/server";

const PROJECT = { id: MOCK_PRIMARY_PROJECT_ID, name: "Healthcare Claims" };

async function findIntegrations() {
  return screen.findByRole("table", { name: "Integrations" }, { timeout: FIRST_RENDER_TIMEOUT_MS });
}

/**
 * The signed-in person and the project list in the shape the app reads them. Without `actions` the person is a platform administrator;
 * otherwise the backend allows exactly those actions.
 */
function answerSession(actions?: string[]) {
  const persona = actions ? personaAllowing(actions) : administratorPersona();
  setMockPersona({ ...persona, userId: "user-1" });
  server.use(
    http.get("*/api/projects", ({ request }) => {
      const isArchivedList = new URL(request.url).searchParams.get("status") === "archived";
      return HttpResponse.json({ items: isArchivedList ? [] : [PROJECT], page: {} });
    }),
  );
}

describe("Integrations screen", () => {
  beforeEach(() => answerSession());

  it("shows an error with a retry when the list can't be loaded", async () => {
    server.use(
      http.get("*/api/projects/:projectId/integrations", () =>
        HttpResponse.json({ detail: "internal detail" }, { status: 500 }),
      ),
    );
    const { user } = renderApp("/integrations");

    const alert = await screen.findByRole("alert", {}, { timeout: FIRST_RENDER_TIMEOUT_MS });
    expect(alert).toHaveTextContent("Something went wrong on our side. Please try again.");
    expect(alert).not.toHaveTextContent("internal detail");

    server.resetHandlers();
    answerSession();
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(
      await within(await findIntegrations()).findByText(/No integrations yet/),
    ).toBeInTheDocument();
  });

  it("adds an integration, takes its credential once and tests it", async () => {
    const { user } = renderApp("/integrations");
    const table = await findIntegrations();
    await within(table).findByText(/No integrations yet/);

    await user.click(screen.getByRole("button", { name: "Add Integration" }));
    const dialog = await screen.findByRole("dialog", { name: "Add integration" });
    await user.click(within(dialog).getByRole("button", { name: "Save integration" }));
    expect(within(dialog).getByText("Enter a name for this integration.")).toBeInTheDocument();

    await user.type(within(dialog).getByLabelText(/^Name/), "Issue Tracker");
    await user.type(within(dialog).getByLabelText(/Server URL/), "https://issues.example.com/mcp");
    await chooseOption(
      user,
      within(dialog).getByRole("combobox", { name: /Authentication/ }),
      "bearer",
    );
    await user.click(within(dialog).getByRole("button", { name: "Save integration" }));

    const credential = await screen.findByRole("dialog", {
      name: "Connect your account to Issue Tracker",
    });
    const field = within(credential).getByLabelText(/^Token/);
    expect(field).toHaveAttribute("type", "password");
    await user.type(field, "tracker-token-123");
    await user.click(within(credential).getByRole("button", { name: "Connect and test" }));

    expect(await screen.findByText(/^Connected\. The server lists/)).toBeInTheDocument();
    expect(receivedCredentials).toEqual([{ token: "tracker-token-123" }]);
    expect(screen.queryByDisplayValue("tracker-token-123")).not.toBeInTheDocument();
    expect(await within(table).findByText("Issue Tracker")).toBeInTheDocument();
  });

  it("keeps the dialog open with the reason when saving is refused", async () => {
    seedMockIntegration({ name: "Issue Tracker" });
    const { user } = renderApp("/integrations");
    await within(await findIntegrations()).findByText("Issue Tracker");

    await user.click(screen.getByRole("button", { name: "Add Integration" }));
    const dialog = await screen.findByRole("dialog", { name: "Add integration" });
    await user.type(within(dialog).getByLabelText(/^Name/), "Issue Tracker");
    await user.type(within(dialog).getByLabelText(/Server URL/), "https://issues.example.com/mcp");
    await user.click(within(dialog).getByRole("button", { name: "Save integration" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("already exists");
  });

  it("synchronises, then approves and activates a tool after showing its definition", async () => {
    const integration = seedMockIntegration();
    const { user } = renderApp(`/integrations?integration=${integration.id}`);
    await findIntegrations();

    await user.click(await screen.findByRole("button", { name: "Synchronise tools" }));
    expect(await screen.findByText("Synchronised: 1 new.")).toBeInTheDocument();
    const tools = screen.getByRole("table", { name: "Integration tools" });
    await user.click(await within(tools).findByRole("button", { name: "Review search_issues" }));

    const dialog = await screen.findByRole("dialog", { name: "Review search_issues" });
    expect(within(dialog).getByText("Searches issues.")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Input schema of listed definition")).toHaveTextContent(
      "query",
    );
    await user.click(within(dialog).getByRole("button", { name: "Approve" }));
    expect(within(dialog).getByText("Choose what calling this tool does.")).toBeInTheDocument();

    await chooseOption(
      user,
      within(dialog).getByRole("combobox", { name: /Effect of a call/ }),
      "external",
    );
    const approval = within(dialog).getByRole("checkbox", { name: /Requires approval/ });
    expect(approval).toBeChecked();
    expect(approval).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: "Activate after approving" }));
    await user.click(within(dialog).getByRole("button", { name: "Approve" }));

    expect(await screen.findByText("search_issues approved and activated.")).toBeInTheDocument();
    expect(await within(tools).findByText("Active")).toBeInTheDocument();
    expect(within(tools).getByRole("button", { name: "Deactivate search_issues" })).toBeEnabled();
  });

  it("shows what changed, and offers only careful effects for a destructive tool", async () => {
    const integration = seedMockIntegration({
      tools: [
        mockCatalogTool({
          remoteName: "wipe",
          status: "changed",
          unavailableReason: "definition_changed",
          changedFields: ["description"],
          current: mockDefinition({
            version: 2,
            description: "Now deletes everything.",
            annotations: { destructiveHint: true },
          }),
          approved: mockDefinition({ description: "Lists things.", reviewState: "approved" }),
        }),
      ],
    });
    const { user } = renderApp(`/integrations?integration=${integration.id}`);

    await user.click(
      await screen.findByRole(
        "button",
        { name: "Review wipe" },
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    );
    const dialog = await screen.findByRole("dialog", { name: "Review wipe" });
    expect(
      within(dialog).getByText(/changed this tool since it was approved: description/),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("Now deletes everything.")).toBeInTheDocument();
    expect(within(dialog).getByText("Lists things.")).toBeInTheDocument();
    expect(
      await readOptionLabels(
        user,
        within(dialog).getByRole("combobox", { name: /Effect of a call/ }),
      ),
    ).toEqual(["Destructive", "External"]);
  });

  it("reports a refused deletion and keeps the integration", async () => {
    seedMockIntegration({ tools: [mockCatalogTool({ assignedAgents: 1 })] });
    const { user } = renderApp("/integrations");
    const table = await findIntegrations();

    await user.click(await within(table).findByRole("button", { name: "Delete Team Tracker" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete integration?" });
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    expect(await screen.findByText(/agents still use tools/)).toBeInTheDocument();
    expect(within(table).getByText("Team Tracker")).toBeInTheDocument();
  });

  it("warns that a token must also be revoked at the provider when disconnecting", async () => {
    const integration = seedMockIntegration();
    const { user } = renderApp(`/integrations?integration=${integration.id}`);

    await user.click(
      await screen.findByRole(
        "button",
        { name: "Disconnect integration" },
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    );
    const dialog = await screen.findByRole("dialog", { name: "Disconnect integration?" });
    expect(dialog).toHaveTextContent("revoke it there too");
    await user.click(within(dialog).getByRole("button", { name: "Disconnect" }));

    const detail = screen.getByRole("region", { name: "Team Tracker" });
    expect(await within(detail).findByText("The integration is disconnected.")).toBeVisible();
  });

  it("keeps connecting an account to people who use tools, and disconnecting all to secrets", async () => {
    answerSession(["tool.create", "tool.update"]);
    const integration = seedMockIntegration({ authType: "bearer" });
    renderApp(`/integrations?integration=${integration.id}`);

    expect(
      await screen.findByRole(
        "button",
        { name: "Connect my account" },
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    ).toBeDisabled();
    expect(screen.getByRole("button", { name: "Disconnect integration" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Synchronise tools" })).toBeEnabled();
  });

  it("stays closed to someone who only runs tools: it is configuration", async () => {
    answerSession(["tool.read", "tool.execute"]);
    renderApp("/integrations");
    expect(
      await screen.findByText(
        "You don't have access to this page",
        {},
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    ).toBeVisible();
  });

  it("lets a person connect and disconnect their own account", async () => {
    answerSession(["tool.read", "tool.execute", "tool.update"]);
    const integration = seedMockIntegration({
      authType: "bearer",
      problem: "credential_unavailable",
    });
    const { user } = renderApp(`/integrations?integration=${integration.id}`);

    await user.click(
      await screen.findByRole(
        "button",
        { name: "Connect my account" },
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    );
    expect(screen.queryByRole("button", { name: "Disconnect my account" })).not.toBeInTheDocument();
    const dialog = await screen.findByRole("dialog", {
      name: "Connect your account to Team Tracker",
    });
    await user.type(within(dialog).getByLabelText(/^Token/), "my-own-token-456");
    await user.click(within(dialog).getByRole("button", { name: /^Connect( and test)?$/ }));
    await waitFor(() => expect(receivedCredentials).toEqual([{ token: "my-own-token-456" }]));

    await user.click(await screen.findByRole("button", { name: "Disconnect my account" }));
    const confirmation = await screen.findByRole("dialog", { name: "Disconnect your account?" });
    expect(confirmation).toHaveTextContent("other users keep theirs");
    await user.click(within(confirmation).getByRole("button", { name: "Disconnect" }));
    expect(await screen.findByRole("button", { name: "Connect my account" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Disconnect my account" })).not.toBeInTheDocument();
  });

  it("connects with an e-mail and an API token, without building a header", async () => {
    answerSession(["tool.read", "tool.execute", "tool.update"]);
    const integration = seedMockIntegration({
      authType: "basic",
      problem: "credential_unavailable",
    });
    const { user } = renderApp(`/integrations?integration=${integration.id}`);

    await user.click(
      await screen.findByRole(
        "button",
        { name: "Connect my account" },
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Connect your account to Team Tracker",
    });
    const username = within(dialog).getByLabelText(/^E-mail or user name/);
    expect(username).toHaveAttribute("type", "text");
    await user.type(username, "jane@example.com");
    await user.type(within(dialog).getByLabelText(/^API token/), "atl-token-789");
    await user.click(within(dialog).getByRole("button", { name: /^Connect( and test)?$/ }));
    await waitFor(() =>
      expect(receivedCredentials).toEqual([
        { username: "jane@example.com", token: "atl-token-789" },
      ]),
    );
  });

  it("sends the person to Microsoft to sign in, with nothing to type", async () => {
    answerSession(["tool.read", "tool.execute", "tool.update"]);
    const leftForSignIn = vi.spyOn(externalNavigation, "goTo").mockImplementation(() => {});
    const integration = seedMockIntegration({
      authType: "entra",
      problem: "credential_unavailable",
    });
    const { user } = renderApp(`/integrations?integration=${integration.id}`);

    await user.click(
      await screen.findByRole(
        "button",
        { name: "Connect my account" },
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Connect your account to Team Tracker",
    });
    expect(within(dialog).queryByRole("textbox")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: /Sign in with Microsoft/ }));
    await waitFor(() => expect(leftForSignIn).toHaveBeenCalledTimes(1));
    expect(leftForSignIn.mock.calls[0][0]).toMatch(/^https:\/\/login\.microsoftonline\.com\//);
    expect(receivedCredentials).toEqual([]);
    leftForSignIn.mockRestore();
  });

  it("explains a Microsoft sign-in that came back refused", async () => {
    const integration = seedMockIntegration({
      authType: "entra",
      problem: "credential_unavailable",
    });
    renderApp(`/integrations?oauth=error&code=wrong_account&integration=${integration.id}`);

    expect(
      await screen.findByText(
        /different Microsoft account/,
        {},
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    ).toBeInTheDocument();
  });

  it("tests the connection after a Microsoft sign-in succeeds", async () => {
    const integration = seedMockIntegration({
      authType: "entra",
      credential: { state: "active", updatedAt: "2026-12-22T10:00:00Z" },
    });
    renderApp(`/integrations?oauth=connected&integration=${integration.id}`);

    expect(
      await screen.findByText(
        /Your Microsoft account is connected/,
        {},
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    ).toBeInTheDocument();
    expect(await screen.findByText(/^Connected\. The server lists/)).toBeInTheDocument();
  });

  it("keeps the account dialog open with the reason when connecting is refused", async () => {
    server.use(
      http.put("*/api/projects/:projectId/integrations/:integrationId/my-credential", () =>
        HttpResponse.json(
          { detail: "only an active member of the project can connect an account" },
          { status: 403 },
        ),
      ),
    );
    const integration = seedMockIntegration({ authType: "bearer" });
    const { user } = renderApp(`/integrations?integration=${integration.id}`);

    await user.click(
      await screen.findByRole(
        "button",
        { name: "Connect my account" },
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Connect your account to Team Tracker",
    });
    await user.type(within(dialog).getByLabelText(/^Token/), "my-own-token-456");
    await user.click(within(dialog).getByRole("button", { name: "Connect and test" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("only an active member");
  });

  it("is closed to someone who may not manage tools", async () => {
    answerSession(["tool.read"]);
    renderApp("/integrations");

    expect(
      await screen.findByText(
        /You don't have access to this page/,
        {},
        { timeout: FIRST_RENDER_TIMEOUT_MS },
      ),
    ).toBeInTheDocument();
  });
});
