import { act, screen, waitFor, within } from "@testing-library/react";
import { chooseOption as pickOption } from "../../test/chooseOption";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import { lookupMockAgent } from "../../test/mocks/agentsHandlers";
import { MOCK_LLM_IDS } from "../../test/mocks/llmConfigurationsHandlers";
import { MOCK_PRIMARY_PROJECT_ID } from "../../test/mocks/projectsMockData";
import { seedMockTool } from "../../test/mocks/toolsHandlers";
import { server } from "../../test/server";

const AGENTS_PATH = "*/api/projects/:projectId/agents";

async function findAgentsTable() {
  const table = await screen.findByRole("table", { name: "Agents" });
  await within(table).findByText("PRD Analyst Agent");
  return table;
}

async function chooseOption(
  user: ReturnType<typeof renderApp>["user"],
  fieldLabel: RegExp,
  optionName: RegExp,
) {
  await user.click(await screen.findByRole("combobox", { name: fieldLabel }));
  await user.click(await screen.findByRole("option", { name: optionName }));
}

/** Types into the Model name combobox, then picks a model from the filtered list. */
async function searchAndChooseModel(
  user: ReturnType<typeof renderApp>["user"],
  searchText: string,
  modelName: string,
) {
  const modelInput = screen.getByRole("combobox", { name: /Model name/ });
  await user.type(modelInput, searchText);
  await user.click(await screen.findByRole("option", { name: new RegExp(`^${modelName}`) }));
}

describe("Agents list", () => {
  it("shows the active project's agents with model, skill names and status", async () => {
    renderApp("/agents");
    const table = await findAgentsTable();

    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual(["Agent", "LLM Model", "Skill", "Status"]);
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(8); // header + 7 agents
    expect(within(rows[1]).getByRole("link", { name: "PRD Analyst Agent" })).toHaveAttribute(
      "href",
      "/agents/agent-prd-analyst",
    );
    expect(within(rows[1]).getByText("gpt-4.1")).toBeInTheDocument();
    // Skill names come from the backend's `skillNames`.
    expect(within(rows[1]).getByText("PRD Analysis")).toBeInTheDocument();
    expect(within(rows[1]).getByText("+1")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Active")).toBeInTheDocument();
    expect(within(rows[6]).getByText("Draft")).toBeInTheDocument();
    expect(within(rows[7]).getByText("Paused")).toBeInTheDocument();
    expect(screen.getByText("7 of 7 agents.")).toBeInTheDocument();
  });

  // The name link is stretched over the whole row/card with CSS (jsdom has no layout, so the
  // click target itself is covered by the browser check); here we guard the single-link structure.
  it("gives every row and card exactly one link, to its agent", async () => {
    const { user } = renderApp("/agents");
    const table = await findAgentsTable();
    within(table)
      .getAllByRole("row")
      .slice(1)
      .forEach((row) => {
        const [rowLink, ...otherLinks] = within(row).getAllByRole("link");
        expect(otherLinks).toHaveLength(0);
        expect(rowLink.getAttribute("href")).toMatch(/^\/agents\/agent-/);
      });

    await user.click(screen.getByRole("radio", { name: "Cards" }));
    const cardList = await screen.findByRole("list", { name: "Agents" });
    within(cardList)
      .getAllByRole("listitem")
      .forEach((card) => expect(within(card).getAllByRole("link")).toHaveLength(1));
  });

  it("filters by search text (name and description) and status, keeping filters in the URL", async () => {
    const { user, router } = renderApp("/agents");
    const table = await findAgentsTable();

    await user.type(screen.getByRole("searchbox", { name: "Search agents" }), "defect");
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(3));
    expect(router.state.location.search).toContain("q=defect");

    await pickOption(user, screen.getByRole("combobox", { name: "Filter by status" }), "paused");
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(2));
    expect(within(table).getByText("Defect Triage Agent")).toBeInTheDocument();
    expect(screen.getByText("1 of 7 agents.")).toBeInTheDocument();
  });

  it("filters a dropdown's options by what is typed into it (every dropdown is a lookup)", async () => {
    const { user } = renderApp("/agents");
    const table = await findAgentsTable();
    const statusFilter = screen.getByRole("combobox", { name: "Filter by status" });
    expect(statusFilter).toHaveValue("All");

    await user.click(statusFilter);
    await user.keyboard("{Control>}a{/Control}pau");
    expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual(["Paused"]);
    await user.keyboard("{Enter}");

    expect(statusFilter).toHaveValue("Paused");
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(2));
  });

  it("switches to the cards view", async () => {
    const { user, router } = renderApp("/agents");
    await findAgentsTable();

    await user.click(screen.getByRole("radio", { name: "Cards" }));
    const cardList = await screen.findByRole("list", { name: "Agents" });
    expect(within(cardList).getAllByRole("listitem")).toHaveLength(7);
    expect(screen.queryByRole("table", { name: "Agents" })).not.toBeInTheDocument();
    expect(router.state.location.search).toContain("view=cards");
  });

  it("shows an error state with retry when agents fail to load", async () => {
    server.use(http.get(AGENTS_PATH, () => HttpResponse.json({ title: "down" }, { status: 503 })));
    const { user } = renderApp("/agents");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side. Please try again.");

    server.resetHandlers();
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    await findAgentsTable();
  });

  it("asks for a project when the user has none", async () => {
    server.use(http.get("*/api/projects", () => HttpResponse.json([])));
    renderApp("/agents");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Select a project in the top bar first.",
    );
  });
});

describe("Agent detail", () => {
  it("shows the overview with the model and its LLM configuration", async () => {
    renderApp("/agents/agent-prd-analyst");

    expect(await screen.findByRole("heading", { name: "PRD Analyst Agent" })).toBeInTheDocument();
    const overview = await screen.findByRole("region", { name: "Overview" });
    expect(within(overview).getByText("Project")).toBeInTheDocument();
    expect(within(overview).getByText("gpt-4.1")).toBeInTheDocument();
    expect(
      await within(overview).findByText("Azure OpenAI · nexora-eastus.openai.azure.com"),
    ).toBeInTheDocument();
  });

  it("lists the agent's mapped tools by name", async () => {
    const agent = lookupMockAgent(MOCK_PRIMARY_PROJECT_ID, "agent-prd-analyst");
    if (!agent) throw new Error("The PRD Analyst Agent is not seeded.");
    agent.tools = ["tool-search", "tool-jira", "tool-gone"];
    server.use(
      http.get("*/api/projects/:projectId/tools", () =>
        HttpResponse.json([
          { id: "tool-search", name: "rag_search", enabled: true, target: "https://rag/search" },
          { id: "tool-jira", name: "create_jira_issue", enabled: false, target: "https://jira" },
          { id: "tool-other", name: "unrelated", enabled: true, target: "https://other" },
        ]),
      ),
    );
    renderApp("/agents/agent-prd-analyst");

    const overview = await screen.findByRole("region", { name: "Overview" });
    const tools = await within(overview).findByRole("list", { name: "Tools" });
    const rows = within(tools).getAllByRole("listitem");
    expect(rows.map((row) => row.textContent)).toEqual([
      "rag_searchhttps://rag/search",
      "create_jira_issuehttps://jiraDisabled",
      "tool-goneNot found in this project",
    ]);
    expect(within(tools).queryByText("unrelated")).not.toBeInTheDocument();
  });

  it("says when no tools are mapped, without reading the project's tools", async () => {
    let toolRequests = 0;
    server.use(
      http.get("*/api/projects/:projectId/tools", () => {
        toolRequests += 1;
        return HttpResponse.json([]);
      }),
    );
    renderApp("/agents/agent-prd-analyst");

    const overview = await screen.findByRole("region", { name: "Overview" });
    expect(await within(overview).findByText("No tools mapped.")).toBeInTheDocument();
    expect(toolRequests).toBe(0);
  });

  it("only has the Overview and Skill tabs", async () => {
    const { user, router } = renderApp("/agents/agent-prd-analyst");
    await screen.findByRole("region", { name: "Overview" });

    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Overview", "Skill"]);
    await user.click(screen.getByRole("tab", { name: "Skill" }));
    const skillPanel = await screen.findByRole("region", { name: "Skill" });
    expect(await within(skillPanel).findByText("PRD Analysis")).toBeInTheDocument();
    expect(router.state.location.search).toBe("?tab=skill");
  });

  it("opens View skill in the read-only file view", async () => {
    const { user, router } = renderApp("/agents/agent-prd-analyst?tab=skill");
    const skillPanel = await screen.findByRole("region", { name: "Skill" });

    await user.click(
      await within(skillPanel).findByRole("link", { name: "View skill PRD Analysis" }),
    );
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(
        "/agents/agent-prd-analyst/skills/skill-prd-analysis",
      ),
    );
    expect(await screen.findByRole("heading", { name: "PRD Analysis" })).toBeInTheDocument();
    expect(await screen.findByText("30 lines")).toBeInTheDocument();
    const codeView = screen.getByRole("textbox", { name: "SKILL.md (read-only)" });
    expect(codeView).toHaveAttribute("readonly");

    await user.click(screen.getAllByRole("button", { name: "Test Skill" })[0]);
    expect(await screen.findByText("skill-prd-analysis ran on sample input.")).toBeInTheDocument();
  });

  it("explains when the skill isn't assigned to the agent", async () => {
    renderApp("/agents/agent-po/skills/skill-defect-analysis");
    expect(await screen.findByText(/isn’t assigned to PO Agent/)).toBeInTheDocument();
  });

  it("pauses and resumes an agent by resending it with the new status", async () => {
    const sentTools: unknown[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "PUT" && request.url.includes("/agents/")) {
        sentTools.push(((await request.clone().json()) as Record<string, unknown>).tools);
      }
    });
    const { user } = renderApp("/agents/agent-prd-analyst");
    const heading = await screen.findByRole("heading", { name: "PRD Analyst Agent" });
    expect(heading.parentElement).toHaveTextContent("Active");
    expect(
      screen.getAllByText("Extracts requirements, gaps and risks from PRDs").length,
    ).toBeGreaterThan(0);

    await user.click(screen.getByRole("button", { name: "Pause" }));
    expect(await screen.findByText("PRD Analyst Agent paused.")).toBeInTheDocument();
    expect(heading.parentElement).toHaveTextContent("Paused");

    await user.click(screen.getByRole("button", { name: "Resume" }));
    expect(await screen.findByText("PRD Analyst Agent resumed.")).toBeInTheDocument();

    // Both status changes send the agent's tools as they are: none is added.
    expect(sentTools).toEqual([[], []]);
    server.events.removeAllListeners();
  });

  it("deletes an agent after confirmation and returns to the list", async () => {
    const { user, router } = renderApp("/agents/agent-qa");
    await screen.findByRole("heading", { name: "QA Agent" });

    await user.click(screen.getByRole("button", { name: "Delete" }));
    const confirmDialog = await screen.findByRole("dialog", { name: "Delete agent?" });
    await user.click(within(confirmDialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(router.state.location.pathname).toBe("/agents"));
    const table = await findAgentsTable();
    expect(within(table).queryByText("QA Agent")).not.toBeInTheDocument();
  });

  it("shows a not-found state for an unknown agent", async () => {
    renderApp("/agents/agent-does-not-exist");
    expect(await screen.findByText(/doesn’t exist or was deleted/)).toBeInTheDocument();
  });
});

describe("Create agent", () => {
  it("saves a draft with its description", async () => {
    const { user, router } = renderApp("/agents/new");
    await user.type(await screen.findByLabelText(/Agent Name/), "Release Planner");
    await user.type(screen.getByLabelText(/Description/), "Plans releases.");
    await user.click(screen.getByRole("button", { name: "Save as Draft" }));

    expect(await screen.findByText("Release Planner saved as draft.")).toBeInTheDocument();
    await waitFor(() =>
      expect(router.state.location.pathname).toMatch(/^\/agents\/release-planner-/),
    );
    const heading = await screen.findByRole("heading", { name: "Release Planner" });
    expect(heading.parentElement).toHaveTextContent("Draft");
    expect(screen.getAllByText("Plans releases.").length).toBeGreaterThan(0);
  });

  it("requires name, LLM configuration, model name and skill to create", async () => {
    const { user } = renderApp("/agents/new");
    await screen.findByRole("heading", { name: "Create agent" });

    await user.click(await screen.findByRole("button", { name: "Create Agent" }));
    expect(await screen.findByText("Enter an agent name.")).toBeInTheDocument();
    expect(screen.getByText("Choose an LLM configuration.")).toBeInTheDocument();
    expect(screen.getByText("Enter the model name.")).toBeInTheDocument();
    expect(screen.getByText("Choose a skill.")).toBeInTheDocument();
    // There's nothing to copy until a skill is chosen.
    expect(screen.getByRole("button", { name: "Edit for This Agent" })).toBeDisabled();
  });

  it("rejects a duplicate agent name", async () => {
    const { user } = renderApp("/agents/new");
    await user.type(await screen.findByLabelText(/Agent Name/), "qa agent");
    await chooseOption(user, /^Provider/, /Anthropic · api\.anthropic\.com/);
    await searchAndChooseModel(user, "sonnet", "Claude Sonnet 5");
    await chooseOption(user, /Skill/, /PRD Analysis/);
    await user.click(screen.getByRole("button", { name: "Create Agent" }));
    // Caught by the form, or by the backend's validation problem (mapped onto the field).
    expect(await screen.findByText("An agent with this name already exists.")).toBeInTheDocument();
  });

  it("previews the chosen skill and creates the agent in the active project", async () => {
    let createdAgent: Record<string, unknown> | null = null;
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "POST" && request.url.endsWith("/agents")) {
        createdAgent = (await request.clone().json()) as Record<string, unknown>;
      }
    });
    const { user, router } = renderApp("/agents/new");

    await user.type(await screen.findByLabelText(/Agent Name/), "Release Notes Agent");
    await chooseOption(user, /^Provider/, /Anthropic · api\.anthropic\.com/);
    await searchAndChooseModel(user, "sonnet", "Claude Sonnet 5");
    await chooseOption(user, /Skill/, /PRD Analysis/);
    await user.type(screen.getByLabelText(/Instructions/), "  Write concise release notes.  ");

    const preview = screen.getByRole("region", { name: "Selected skill preview" });
    expect(await within(preview).findByText("v2.4")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Create Agent" }));
    expect(await screen.findByText("Release Notes Agent created.")).toBeInTheDocument();
    await waitFor(() =>
      expect(router.state.location.pathname).toMatch(/^\/agents\/release-notes-agent-/),
    );
    expect(await screen.findByRole("heading", { name: "Release Notes Agent" })).toBeInTheDocument();
    expect(createdAgent).toMatchObject({
      name: "Release Notes Agent",
      status: "Active",
      modelId: "claude-sonnet-5",
      llmId: "3f1c2a10-0000-4000-8000-000000000002",
      skills: ["skill-prd-analysis"],
      instructions: "Write concise release notes.",
      // Only the tools mapped on the form: none is added for the agent.
      tools: [],
    });
    server.events.removeAllListeners();
  });

  it("saves an agent-specific copy of the skill with the new agent", async () => {
    const copyWrites: Array<{ path: string; body: Record<string, unknown> }> = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "PUT" && /\/agents\/[^/]+\/skills\//.test(request.url)) {
        copyWrites.push({
          path: new URL(request.url).pathname,
          body: (await request.clone().json()) as Record<string, unknown>,
        });
      }
    });
    const { user, router } = renderApp("/agents/new");

    await user.type(await screen.findByLabelText(/Agent Name/), "Copy Agent");
    await chooseOption(user, /^Provider/, /Anthropic · api\.anthropic\.com/);
    await searchAndChooseModel(user, "sonnet", "Claude Sonnet 5");
    await chooseOption(user, /Skill/, /PRD Analysis/);
    const preview = screen.getByRole("region", { name: "Selected skill preview" });
    expect(await within(preview).findByText("v2.4")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Edit for This Agent" }));
    const skillEditor = await screen.findByRole("textbox", { name: "Edit SKILL.md" });
    await user.type(skillEditor, "\nOnly for the copy agent.");
    await user.click(screen.getByRole("button", { name: "Save as Agent Copy" }));
    expect(
      await screen.findByText("Agent-specific copy saved. It's used when you save the agent."),
    ).toBeInTheDocument();

    await user.click(await screen.findByRole("button", { name: "Create Agent" }));
    expect(await screen.findByText("Copy Agent created.")).toBeInTheDocument();
    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/agents\/copy-agent-/));
    expect(copyWrites).toHaveLength(1);
    expect(copyWrites[0].path).toMatch(
      /^\/api\/projects\/project-healthcare-claims\/agents\/copy-agent-[\w-]+\/skills\/skill-prd-analysis$/,
    );
    expect(String(copyWrites[0].body.body)).toContain("Only for the copy agent.");

    // The agent now lists its copy under the copy's own id; it is shown by the original's name.
    await act(() => router.navigate(`${router.state.location.pathname}?tab=skill`));
    expect(await screen.findByText("PRD Analysis")).toBeInTheDocument();
    expect(screen.getByText("Agent-specific copy")).toBeInTheDocument();

    // Editing the copy again addresses it by that id (the library id would 404).
    // The editor shows the saved copy, not the original, and edits start from its files.
    await act(() => router.navigate(`${router.state.location.pathname}/edit`));
    const editPreview = await screen.findByRole("region", { name: "Selected skill preview" });
    expect(await within(editPreview).findByText("Agent-specific copy")).toBeInTheDocument();
    expect(within(editPreview).queryByText("Using original")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Edit for This Agent" }));
    const copyEditor = await screen.findByRole("textbox", { name: "Edit SKILL.md" });
    await waitFor(() =>
      expect((copyEditor as HTMLTextAreaElement).value).toContain("Only for the copy agent."),
    );
    await user.type(copyEditor, "\nSecond edit.");
    await user.click(screen.getByRole("button", { name: "Save as Agent Copy" }));
    await user.click(await screen.findByRole("button", { name: "Save Agent" }));
    await waitFor(() => expect(copyWrites).toHaveLength(2));
    expect(copyWrites[1].path).toMatch(/\/agents\/(copy-agent-[\w-]+)\/skills\/agent-\1-\w+$/);
    expect(String(copyWrites[1].body.body)).toContain("Only for the copy agent.");
    expect(String(copyWrites[1].body.body)).toContain("Second edit.");
    expect(await screen.findByText("Copy Agent updated.")).toBeInTheDocument();
    server.events.removeAllListeners();
  });

  // Three saves of one agent: given more time, as the whole suite running in parallel slows it.
  /** Records each `PUT …/tools/{toolId}`: approval is saved on the agent's mapped tools. */
  function recordToolWrites() {
    const toolWrites: Array<{ toolId: string; body: Record<string, unknown> }> = [];
    server.events.on("request:start", async ({ request }) => {
      const match = /\/tools\/([^/]+)$/.exec(new URL(request.url).pathname);
      if (request.method === "PUT" && match) {
        toolWrites.push({
          toolId: decodeURIComponent(match[1]),
          body: (await request.clone().json()) as Record<string, unknown>,
        });
      }
    });
    return toolWrites;
  }

  function seedJiraTool(overrides: Record<string, unknown> = {}) {
    seedMockTool({
      id: "tool-jira",
      projectId: MOCK_PRIMARY_PROJECT_ID,
      name: "create_jira_issue",
      kind: "http",
      enabled: true,
      target: "https://jira",
      timeoutSeconds: 45,
      requiresApproval: false,
      ...overrides,
    });
  }

  it(
    "requires approval on the agent's mapped tools, and can turn it off again",
    { timeout: 40_000 },
    async () => {
      seedJiraTool();
      const toolWrites = recordToolWrites();
      const { user, router } = renderApp("/agents/new");
      /** Waits for the save to return to the agent's page, then opens its editor. */
      async function editAgentAgain() {
        await waitFor(() =>
          expect(router.state.location.pathname).toMatch(/^\/agents\/careful-agent-[\w-]+$/),
        );
        await screen.findByRole("heading", { name: "Careful Agent", level: 1 });
        await act(() => router.navigate(`${router.state.location.pathname}/edit`));
        return screen.findByRole(
          "checkbox",
          { name: /Requires approval/ },
          { timeout: FIRST_RENDER_TIMEOUT_MS },
        );
      }

      const approvalBox = await screen.findByRole("checkbox", { name: /Requires approval/ });
      // Approval is saved on the agent's mapped tools, so a tool comes first.
      expect(approvalBox).toBeDisabled();
      await user.type(screen.getByLabelText(/Agent Name/), "Careful Agent");
      await chooseOption(user, /^Provider/, /Anthropic · api\.anthropic\.com/);
      await searchAndChooseModel(user, "sonnet", "Claude Sonnet 5");
      await chooseOption(user, /Skill/, /PRD Analysis/);
      await user.click(await screen.findByRole("checkbox", { name: /create_jira_issue/ }));
      expect(approvalBox).toBeEnabled();
      expect(approvalBox).not.toBeChecked();
      await user.click(approvalBox);
      await user.click(screen.getByRole("button", { name: "Create Agent" }));

      expect(await screen.findByText("Careful Agent created.")).toBeInTheDocument();
      await waitFor(() => expect(toolWrites).toHaveLength(1));
      expect(toolWrites[0].toolId).toBe("tool-jira");
      // Only approval changes: the tool's other settings go back as they were read.
      expect(toolWrites[0].body).toEqual({
        name: "create_jira_issue",
        kind: "http",
        enabled: true,
        target: "https://jira",
        timeoutSeconds: 45,
        requiresApproval: true,
      });

      // Editing again shows the tools' setting; turning it off saves that on the tool.
      const editBox = await editAgentAgain();
      await waitFor(() => expect(editBox).toBeChecked());
      await user.click(editBox);
      await user.click(screen.getByRole("button", { name: "Save Agent" }));
      expect(await screen.findByText("Careful Agent updated.")).toBeInTheDocument();
      await waitFor(() => expect(toolWrites).toHaveLength(2));
      expect(toolWrites[1]).toMatchObject({
        toolId: "tool-jira",
        body: { requiresApproval: false },
      });

      // Saving without touching the box changes no tool.
      const untouchedBox = await editAgentAgain();
      await waitFor(() => expect(untouchedBox).toBeEnabled());
      expect(untouchedBox).not.toBeChecked();
      await user.click(screen.getByRole("button", { name: "Save Agent" }));
      expect(await screen.findByText("Careful Agent updated.")).toBeInTheDocument();
      expect(toolWrites).toHaveLength(2);
      server.events.removeAllListeners();
    },
  );

  it(
    "adds approval to a newly mapped tool when the agent requires it",
    { timeout: 40_000 },
    async () => {
      seedJiraTool();
      seedMockTool({
        id: "tool-wiki",
        projectId: MOCK_PRIMARY_PROJECT_ID,
        name: "search_wiki",
        enabled: true,
        target: "https://wiki",
        requiresApproval: false,
      });
      const toolWrites = recordToolWrites();
      const { user, router } = renderApp("/agents/new");
      async function editAgentAgain() {
        await waitFor(() =>
          expect(router.state.location.pathname).toMatch(/^\/agents\/mapped-agent-[\w-]+$/),
        );
        await screen.findByRole("heading", { name: "Mapped Agent", level: 1 });
        await act(() => router.navigate(`${router.state.location.pathname}/edit`));
        return screen.findByRole(
          "checkbox",
          { name: /Requires approval/ },
          { timeout: FIRST_RENDER_TIMEOUT_MS },
        );
      }

      // Approval on, with one tool mapped.
      const approvalBox = await screen.findByRole("checkbox", { name: /Requires approval/ });
      await user.type(screen.getByLabelText(/Agent Name/), "Mapped Agent");
      await chooseOption(user, /^Provider/, /Anthropic · api\.anthropic\.com/);
      await searchAndChooseModel(user, "sonnet", "Claude Sonnet 5");
      await chooseOption(user, /Skill/, /PRD Analysis/);
      await user.click(await screen.findByRole("checkbox", { name: /create_jira_issue/ }));
      await user.click(approvalBox);
      await user.click(screen.getByRole("button", { name: "Create Agent" }));
      expect(await screen.findByText("Mapped Agent created.")).toBeInTheDocument();
      expect(toolWrites.map((write) => write.toolId)).toEqual(["tool-jira"]);

      // The box is left as it is; only a tool is added, and only that tool is updated.
      const editBox = await editAgentAgain();
      await waitFor(() => expect(editBox).toBeChecked());
      await user.click(await screen.findByRole("checkbox", { name: /search_wiki/ }));
      await user.click(screen.getByRole("button", { name: "Save Agent" }));
      expect(await screen.findByText("Mapped Agent updated.")).toBeInTheDocument();
      expect(toolWrites).toHaveLength(2);
      expect(toolWrites[1]).toMatchObject({
        toolId: "tool-wiki",
        body: { requiresApproval: true },
      });

      // Saving again: every mapped tool already requires approval, so no tool is updated.
      const lastBox = await editAgentAgain();
      await waitFor(() => expect(lastBox).toBeChecked());
      await user.click(screen.getByRole("button", { name: "Save Agent" }));
      expect(await screen.findByText("Mapped Agent updated.")).toBeInTheDocument();
      expect(toolWrites).toHaveLength(2);
      server.events.removeAllListeners();
    },
  );

  it("searches the chosen connection's models, and clears the model when the connection changes", async () => {
    const { user } = renderApp("/agents/new");
    const modelInput = await screen.findByRole("combobox", { name: /Model name/ });
    expect(modelInput).toBeDisabled();

    await chooseOption(user, /^Provider/, /Anthropic · api\.anthropic\.com/);
    await waitFor(() => expect(modelInput).toBeEnabled());
    await user.type(modelInput, "opus");
    const listbox = await screen.findByRole("listbox", { name: /Model name/ });
    await waitFor(() =>
      expect(
        within(listbox)
          .getAllByRole("option")
          .map((option) => option.textContent),
      ).toEqual(["Claude Opus 5Anthropic · claude-opus-5"]),
    );
    await user.keyboard("{Enter}");
    expect(modelInput).toHaveValue("Claude Opus 5");

    await chooseOption(user, /^Provider/, /Azure OpenAI · nexora-dev/);
    expect(modelInput).toHaveValue("");
    await user.type(modelInput, "zzz");
    expect(await screen.findByText("No matches. Try a different search.")).toBeInTheDocument();
  });

  it("stays signed in when the provider rejects the connection's key while listing models", async () => {
    server.use(
      http.get("*/api/admin/llm-configurations/:configurationId/models", () =>
        HttpResponse.json(
          { title: "Unauthorized", status: 401, detail: "Incorrect API key provided." },
          { status: 401 },
        ),
      ),
    );
    const { user, router } = renderApp("/agents/new");
    await chooseOption(user, /^Provider/, /Anthropic · api\.anthropic\.com/);
    await user.click(screen.getByRole("combobox", { name: /Model name/ }));

    expect(
      await screen.findByText(
        "Couldn't load models: A connected service rejected the request: Incorrect API key provided.",
      ),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/agents/new");
  });

  it("explains when skills can't be loaded", async () => {
    server.use(
      http.get("*/api/skills", () => HttpResponse.json({ title: "down" }, { status: 500 })),
    );
    const { user } = renderApp("/agents/new");
    await user.click(await screen.findByRole("combobox", { name: /Skill/ }));
    expect(
      await screen.findByText("Couldn't load skills. Refresh to try again."),
    ).toBeInTheDocument();
  });

  it("offers the library's active and draft skills, but not inactive ones", async () => {
    const { user } = renderApp("/agents/new");
    await user.click(await screen.findByRole("combobox", { name: /Skill/ }));
    const listbox = await screen.findByRole("listbox");
    expect(
      await within(listbox).findByRole("option", { name: /PRD Analysis/ }),
    ).toBeInTheDocument();
    expect(within(listbox).getByRole("option", { name: /Defect Analysis/ })).toBeInTheDocument();
    expect(
      within(listbox).queryByRole("option", { name: /Documentation Generation/ }),
    ).not.toBeInTheDocument();
  });
});

describe("Edit an agent that has its own skill copy", () => {
  const COPY_ID = "agent-agent-po-8f9b2a9683764468bfedabecf6c032f0";

  it("shows and keeps the copy, and never asks the Skill Library for the copy's id", async () => {
    const requests: string[] = [];
    const agentPutBodies: Array<Record<string, unknown>> = [];
    server.events.on("request:start", async ({ request }) => {
      const { pathname } = new URL(request.url);
      requests.push(`${request.method} ${pathname}`);
      if (request.method === "PUT" && pathname.endsWith("/agents/agent-po")) {
        agentPutBodies.push((await request.clone().json()) as Record<string, unknown>);
      }
    });
    // The agent's response names its copy without the original (no `skillNames`).
    server.use(
      http.get(`${AGENTS_PATH}/agent-po`, () =>
        HttpResponse.json({
          id: "agent-po",
          name: "PO Agent",
          description: "",
          status: "Active",
          scope: "Project",
          modelId: "gpt-4.1",
          llmId: MOCK_LLM_IDS.azureEastUs,
          instructions: "Write stories.",
          skills: [COPY_ID],
          skillNames: [],
          tools: [],
        }),
      ),
      http.get(`${AGENTS_PATH}/agent-po/skills/${COPY_ID}`, () =>
        HttpResponse.json({
          id: COPY_ID,
          name: "Story Writing (PO copy)",
          version: "1.2.0",
          description: "Stories the PO's way.",
          status: "Active",
          body: "---\nname: Story Writing (PO copy)\n---\nOnly for the PO agent.",
        }),
      ),
      http.put(`${AGENTS_PATH}/agent-po/skills/${COPY_ID}`, () => HttpResponse.json({})),
    );
    const { user } = renderApp("/agents/agent-po/edit");

    const preview = await screen.findByRole("region", { name: "Selected skill preview" });
    expect(await within(preview).findAllByText("Story Writing (PO copy)")).not.toHaveLength(0);
    expect(within(preview).getByText("Agent-specific copy")).toBeInTheDocument();
    expect(within(preview).queryByText("Using original")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Save Agent" }));
    expect(await screen.findByText("PO Agent updated.")).toBeInTheDocument();
    expect(agentPutBodies[0]?.skills).toEqual([COPY_ID]);
    // Saving the agent saves its copy too, under the copy's own id.
    expect(requests).toContain(
      `PUT /api/projects/${MOCK_PRIMARY_PROJECT_ID}/agents/agent-po/skills/${COPY_ID}`,
    );
    expect(requests.some((request) => request.includes(`/api/skills/${COPY_ID}`))).toBe(false);
    server.events.removeAllListeners();
  });

  it("saves the copy the agent lists, when skillNames holds names, not ids", async () => {
    const NEW_COPY_ID = "agent-agent-po-1f2e3d4c5b6a79881f2e3d4c5b6a7988";
    // The backend names skills in `skillNames` and keeps the agent's skills as its own copies,
    // so the library id isn't an agent skill: a PUT to it is a 404.
    let agentSkills = { skills: [COPY_ID], skillNames: ["Story Writing"] };
    const skillPuts: Array<{ skillId: string; body: Record<string, unknown> }> = [];
    const agentResponse = () => ({
      id: "agent-po",
      name: "PO Agent",
      description: "",
      status: "Active",
      scope: "Project",
      modelId: "gpt-4.1",
      llmId: MOCK_LLM_IDS.azureEastUs,
      instructions: "Write stories.",
      tools: ["tool-rag"],
      ...agentSkills,
    });
    const copyResponse = (id: string, name: string) => ({
      id,
      name,
      version: "1.0.0",
      status: "Active",
      body: `---\nname: ${name}\n---\nThe agent's copy.`,
      requiredTools: [],
      requiresApproval: false,
    });
    server.use(
      http.get(`${AGENTS_PATH}/agent-po`, () => HttpResponse.json(agentResponse())),
      http.put(`${AGENTS_PATH}/agent-po`, () => {
        // Choosing another library skill gives the agent a new copy of it.
        agentSkills = { skills: [NEW_COPY_ID], skillNames: ["PRD Analysis"] };
        return HttpResponse.json(agentResponse());
      }),
      http.get(`${AGENTS_PATH}/agent-po/skills/:skillId`, ({ params }) =>
        params.skillId === NEW_COPY_ID
          ? HttpResponse.json(copyResponse(NEW_COPY_ID, "PRD Analysis"))
          : HttpResponse.json(copyResponse(COPY_ID, "Story Writing")),
      ),
      http.put(`${AGENTS_PATH}/agent-po/skills/:skillId`, async ({ params, request }) => {
        if (params.skillId !== NEW_COPY_ID) {
          return HttpResponse.json({ title: "Not Found", status: 404 }, { status: 404 });
        }
        skillPuts.push({
          skillId: String(params.skillId),
          body: (await request.json()) as Record<string, unknown>,
        });
        return HttpResponse.json(copyResponse(NEW_COPY_ID, "PRD Analysis"));
      }),
    );
    const { user } = renderApp("/agents/agent-po/edit");

    await chooseOption(user, /Skill/, /PRD Analysis/);
    await user.click(screen.getByRole("button", { name: "Save Agent" }));

    expect(await screen.findByText("PO Agent updated.")).toBeInTheDocument();
    expect(skillPuts).toHaveLength(1);
    expect(skillPuts[0].skillId).toBe(NEW_COPY_ID);
    // Only `UpdateSkillRequest`'s fields: the backend rejects any other, and approval is a tool
    // setting now.
    expect(Object.keys(skillPuts[0].body).sort()).toEqual(
      [
        "body",
        "category",
        "conflicts",
        "description",
        "hasCode",
        "name",
        "provenance",
        "reviewed",
        "status",
        "version",
      ].sort(),
    );
  });

  /** An agent with its own copy of PRD Analysis; `skillNames` gives the original's id or only a name. */
  function serveAgentWithPrdCopy(skillNames: string[]) {
    const skillPuts: Array<{ skillId: string; body: Record<string, unknown> }> = [];
    const agentResponse = {
      id: "agent-po",
      name: "PO Agent",
      description: "",
      status: "Active",
      scope: "Project",
      modelId: "gpt-4.1",
      llmId: MOCK_LLM_IDS.azureEastUs,
      instructions: "Write stories.",
      tools: [],
      skills: [COPY_ID],
      skillNames,
    };
    server.use(
      http.get(`${AGENTS_PATH}/agent-po`, () => HttpResponse.json(agentResponse)),
      http.put(`${AGENTS_PATH}/agent-po`, () => HttpResponse.json(agentResponse)),
      http.get(`${AGENTS_PATH}/agent-po/skills/${COPY_ID}`, () =>
        HttpResponse.json({
          id: COPY_ID,
          name: "PRD Analysis",
          version: "v2.3",
          status: "Active",
          body: "---\nname: PRD Analysis\n---\nThe agent's old copy.",
        }),
      ),
      http.put(`${AGENTS_PATH}/agent-po/skills/:skillId`, async ({ params, request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        skillPuts.push({ skillId: String(params.skillId), body });
        return HttpResponse.json({ ...body, id: params.skillId });
      }),
    );
    return skillPuts;
  }

  it("replaces the agent's copy with the Skill Library's current version when that is chosen", async () => {
    const skillPuts = serveAgentWithPrdCopy(["skill-prd-analysis"]);
    const { user } = renderApp("/agents/agent-po/edit");

    // The agent's copy is chosen; the library's version is offered beside it.
    const skillSelect = await screen.findByRole("combobox", { name: /Skill/ });
    const preview = await screen.findByRole("region", { name: "Selected skill preview" });
    expect(await within(preview).findByText("Agent-specific copy")).toBeInTheDocument();
    await user.click(skillSelect);
    await user.click(await screen.findByRole("option", { name: /Skill Library · v2\.4/ }));
    await user.click(screen.getByRole("button", { name: "Save Agent" }));

    expect(await screen.findByText("PO Agent updated.")).toBeInTheDocument();
    expect(skillPuts).toHaveLength(1);
    expect(skillPuts[0].skillId).toBe(COPY_ID);
    expect(skillPuts[0].body).toMatchObject({ version: "v2.4" });
    expect(skillPuts[0].body.body).not.toContain("The agent's old copy.");
    expect(skillPuts[0].body.body).toContain("Read the PRD end to end.");
  });

  it("keeps the agent's copy when it stays chosen", async () => {
    const skillPuts = serveAgentWithPrdCopy(["skill-prd-analysis"]);
    const { user } = renderApp("/agents/agent-po/edit");

    const preview = await screen.findByRole("region", { name: "Selected skill preview" });
    expect(await within(preview).findByText("Agent-specific copy")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save Agent" }));

    expect(await screen.findByText("PO Agent updated.")).toBeInTheDocument();
    expect(skillPuts).toHaveLength(1);
    expect(skillPuts[0].body.body).toContain("The agent's old copy.");
  });

  it("uses the library's version when it is chosen for a copy whose original isn't named", async () => {
    const skillPuts = serveAgentWithPrdCopy(["PRD Analysis"]);
    const { user } = renderApp("/agents/agent-po/edit");

    await screen.findByRole("combobox", { name: /Skill/ });
    await chooseOption(user, /Skill/, /PRD Analysis.*v2\.4/);
    await user.click(screen.getByRole("button", { name: "Save Agent" }));

    expect(await screen.findByText("PO Agent updated.")).toBeInTheDocument();
    expect(skillPuts).toHaveLength(1);
    expect(skillPuts[0].skillId).toBe(COPY_ID);
    expect(skillPuts[0].body.body).toContain("Read the PRD end to end.");
  });
});
