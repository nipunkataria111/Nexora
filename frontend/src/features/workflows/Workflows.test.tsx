import { screen, waitFor, within } from "@testing-library/react";
import { chooseOption, readOptionLabels } from "../../test/chooseOption";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderApp } from "../../test/renderApp";
import { server } from "../../test/server";

const WORKFLOWS_PATH = "*/api/projects/:projectId/workflows";

async function findWorkflowsTable() {
  const table = await screen.findByRole("table", { name: "Workflows" });
  await within(table).findByText("PRD to Backlog");
  return table;
}

function getStepCards() {
  return within(screen.getByRole("list", { name: "Workflow steps" })).getAllByRole("listitem");
}

describe("Workflows list", () => {
  it("shows the active project's workflows, without run stats or scope", async () => {
    renderApp("/workflows");
    const table = await findWorkflowsTable();

    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual(["Workflow", "Status", "Actions"]);
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(5); // header + 4 workflows
    expect(within(rows[1]).getByRole("link", { name: "PRD to Backlog" })).toHaveAttribute(
      "href",
      "/workflows/workflow-prd-to-backlog",
    );
    expect(within(rows[1]).getByText("Active")).toBeInTheDocument();
    expect(within(rows[4]).getByText("Inactive")).toBeInTheDocument();
    expect(within(rows[4]).getByRole("button", { name: "Activate Sprint Summary" })).toBeVisible();
    expect(screen.getByText("4 of 4 workflows")).toBeInTheDocument();
  });

  it("filters by search text and status, keeping filters in the URL", async () => {
    const { user, router } = renderApp("/workflows");
    const table = await findWorkflowsTable();

    await user.type(screen.getByRole("searchbox", { name: "Search workflows" }), "code");
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(2));
    expect(within(table).getByText("Code Review Flow")).toBeInTheDocument();
    await waitFor(() => expect(router.state.location.search).toContain("q=code"));

    await user.clear(screen.getByRole("searchbox", { name: "Search workflows" }));
    await chooseOption(
      user,
      screen.getByRole("combobox", { name: "Filter by status" }),
      "inactive",
    );
    expect(await within(table).findByText("Sprint Summary")).toBeInTheDocument();
    expect(within(table).getAllByRole("row")).toHaveLength(2);
    await waitFor(() => expect(router.state.location.search).toBe("?status=inactive"));
  });

  it("duplicates, pauses and deletes a workflow from its row", async () => {
    const requests: string[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method !== "GET") {
        requests.push(
          `${request.method} ${new URL(request.url).pathname} ${await request.clone().text()}`,
        );
      }
    });
    const { user } = renderApp("/workflows");
    const table = await findWorkflowsTable();

    await user.click(within(table).getByRole("button", { name: "Duplicate Code Review Flow" }));
    expect(await screen.findByText("Code Review Flow (copy) created (inactive).")).toBeVisible();
    const copyRow = (await within(table).findByText("Code Review Flow (copy)")).closest("tr");
    expect(within(copyRow as HTMLElement).getByText("Inactive")).toBeInTheDocument();

    await user.click(within(table).getByRole("button", { name: "Deactivate PRD to Backlog" }));
    expect(await screen.findByText("PRD to Backlog deactivated.")).toBeVisible();
    // Each action is one request to its own endpoint; nothing is fetched first.
    expect(requests).toEqual([
      'POST /api/projects/project-healthcare-claims/workflows/workflow-code-review/duplicate {"name":"Code Review Flow (copy)"}',
      'PUT /api/projects/project-healthcare-claims/workflows/workflow-prd-to-backlog/status {"status":"Inactive"}',
    ]);
    server.events.removeAllListeners();
    expect(
      await within(table).findByRole("button", { name: "Activate PRD to Backlog" }),
    ).toBeVisible();

    await user.click(within(table).getByRole("button", { name: "Delete Sprint Summary" }));
    const confirmDialog = await screen.findByRole("dialog", { name: "Delete workflow?" });
    await user.click(within(confirmDialog).getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("Sprint Summary was deleted.")).toBeVisible();
    expect(within(table).queryByText("Sprint Summary")).not.toBeInTheDocument();
  });

  it("shows an error state with retry when workflows fail to load", async () => {
    server.use(
      http.get(WORKFLOWS_PATH, () => HttpResponse.json({ title: "down" }, { status: 503 })),
    );
    const { user } = renderApp("/workflows");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side. Please try again.");

    server.resetHandlers();
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    await findWorkflowsTable();
  });

  it("sends signed-out users to sign-in", async () => {
    server.use(
      // What the backend sends when the token is missing or expired.
      http.get(WORKFLOWS_PATH, () =>
        HttpResponse.json(
          { title: "Authentication required", status: 401, code: "auth.required" },
          { status: 401, headers: { "WWW-Authenticate": 'Bearer error="invalid_token"' } },
        ),
      ),
    );
    const { router } = renderApp("/workflows");
    expect(await screen.findByRole("heading", { name: "Sign in to NEXORA" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/sign-in");
  });
});

describe("Create workflow", () => {
  it("validates the form, then creates a workflow of the chosen type and opens it in edit mode", async () => {
    const { user, router } = renderApp("/workflows");
    await findWorkflowsTable();

    await user.click(screen.getByRole("button", { name: "Create workflow" }));
    const dialog = await screen.findByRole("dialog", { name: "Create workflow" });
    const typeSelect = await within(dialog).findByRole("combobox", { name: /Workflow type/ });
    await waitFor(() => expect(typeSelect).toHaveValue("Sequential Workflows"));

    await user.click(within(dialog).getByRole("button", { name: "Create and open builder" }));
    expect(within(dialog).getByText("Enter a workflow name.")).toBeVisible();
    expect(within(dialog).getByText("Describe what this workflow automates.")).toBeVisible();

    await user.type(within(dialog).getByLabelText(/Name/), "prd to backlog");
    await user.click(within(dialog).getByRole("button", { name: "Create and open builder" }));
    expect(within(dialog).getByText("A workflow with this name already exists.")).toBeVisible();

    await user.clear(within(dialog).getByLabelText(/Name/));
    await user.type(within(dialog).getByLabelText(/Name/), "Release Notes Pipeline");
    await user.type(within(dialog).getByLabelText(/^Description/), "Draft release notes.");
    await chooseOption(user, typeSelect, "type-handoff");
    expect(
      within(dialog).getByText("Agents pass control to each other based on the conversation."),
    ).toBeVisible();
    let createBody: unknown = null;
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "POST") createBody = await request.clone().json();
    });
    await user.click(within(dialog).getByRole("button", { name: "Create and open builder" }));

    expect(
      await screen.findByText("Release Notes Pipeline created (inactive until you activate it)."),
    ).toBeVisible();
    // `CreateWorkflowRequest` takes only these fields.
    expect(createBody).toEqual({
      workflowTypeId: "type-handoff",
      name: "Release Notes Pipeline",
      description: "Draft release notes.",
      status: "Inactive",
    });
    server.events.removeAllListeners();
    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/workflows\/[\w-]+$/));
    expect(await screen.findByRole("heading", { name: "Release Notes Pipeline" })).toBeVisible();
    // A new workflow opens ready to edit.
    expect(screen.getByRole("button", { name: "Done editing" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("complementary", { name: "Edit steps" })).toBeVisible();
  });
});

describe("Workflow builder", () => {
  it("shows the backend's step graph in order", async () => {
    renderApp("/workflows/workflow-prd-to-backlog");

    expect(await screen.findByRole("heading", { name: "PRD to Backlog" })).toBeVisible();
    expect(screen.getByText("v3")).toBeVisible();
    const builderTab = screen.getByRole("tab", { name: /^Builder/ });
    expect(builderTab).toHaveTextContent("Builder7");
    const cards = getStepCards();
    expect(cards).toHaveLength(7);
    expect(within(cards[1]).getByText("PRD Analysis")).toBeVisible();
    // The agent's name from the step, without loading the project's agents.
    expect(within(cards[1]).getByText("PRD Analyst Agent")).toBeVisible();
    expect(screen.queryByText("agent-prd-analyst")).not.toBeInTheDocument();
    expect(within(cards[2]).getByText("Requirement Review")).toBeVisible();
    // No step-type legend or "simulate a failed step" option above the canvas.
    expect(screen.queryByRole("list", { name: "Step types" })).not.toBeInTheDocument();
    expect(screen.queryByText("Simulate a failed step in test runs")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("test-runs the saved workflow as a dry run, without executing anything", async () => {
    const { user } = renderApp("/workflows/workflow-sprint-summary");
    await screen.findByRole("heading", { name: "Sprint Summary" });

    await user.click(screen.getByRole("button", { name: "Test run" }));
    expect(
      await screen.findByText("Test run passed: 3 steps would run. Nothing was executed."),
    ).toBeVisible();
    // A dry run doesn't change the run state.
    expect(screen.getByText("Not run yet")).toBeVisible();

    // Unsaved changes have to be saved first.
    await user.click(screen.getByRole("button", { name: "Edit mode" }));
    await user.click(screen.getByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("button", { name: "Test run" }));
    expect(
      await screen.findByText("Save your changes first: the test run checks the saved workflow."),
    ).toBeVisible();

    // Issues are reported like validation issues.
    await user.clear(screen.getByLabelText(/Step name/));
    await user.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("Sprint Summary saved.");
    await user.click(screen.getByRole("button", { name: "Test run" }));
    expect(await screen.findByText("The test run found 1 issue to fix.")).toBeVisible();
    expect(screen.getByText(/Give every step an objective\./)).toBeVisible();
  });

  it("edits and saves steps, then validates the saved workflow with the backend", async () => {
    let savedSteps: Array<Record<string, unknown>> = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "PUT" && request.url.includes("/workflows/")) {
        const body = (await request.clone().json()) as { steps: Array<Record<string, unknown>> };
        savedSteps = body.steps;
      }
    });
    const { user } = renderApp("/workflows/workflow-sprint-summary");
    await screen.findByRole("heading", { name: "Sprint Summary" });

    await user.click(screen.getByRole("button", { name: "Edit mode" }));
    await chooseOption(user, screen.getByRole("combobox", { name: "Step type" }), "approval");
    await user.click(screen.getByRole("button", { name: "Add" }));
    expect(getStepCards()).toHaveLength(4);
    expect(screen.getByLabelText(/Step name/)).toHaveValue("New approval step");
    // Approval steps have no performer field on the backend.
    expect(screen.getByLabelText(/Performed by/)).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Validate" }));
    expect(
      await screen.findByText("Save your changes first: the validation checks the saved workflow."),
    ).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Move earlier" }));
    expect(within(getStepCards()[1]).getByText("New approval step")).toBeVisible();
    await user.clear(screen.getByLabelText(/Step name/));

    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Sprint Summary saved.")).toBeVisible();
    // Saving ends the edit.
    expect(screen.getByRole("button", { name: "Edit mode" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
    expect(screen.queryByRole("complementary", { name: "Edit steps" })).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /^Builder/ })).toHaveTextContent("Builder4");
    expect(savedSteps.map((step) => step.type)).toEqual(["trigger", "approval", "agent", "end"]);
    expect(savedSteps[0].nextStepId).toBe(savedSteps[1].stepId);
    expect(savedSteps[2]).toMatchObject({ agentId: "agent-pm", objective: "Summarize Sprint" });

    await user.click(screen.getByRole("button", { name: "Validate" }));
    expect(await screen.findByText("The validation found 1 issue to fix.")).toBeVisible();
    expect(screen.getByText(/Give every step an objective\./)).toBeVisible();
    server.events.removeAllListeners();
  });

  it("picks an agent step's performer from the project's agents", async () => {
    let savedSteps: Array<Record<string, unknown>> = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "PUT" && request.url.includes("/workflows/")) {
        const body = (await request.clone().json()) as { steps: Array<Record<string, unknown>> };
        savedSteps = body.steps;
      }
    });
    const { user } = renderApp("/workflows/workflow-sprint-summary");
    await screen.findByRole("heading", { name: "Sprint Summary" });

    await user.click(screen.getByRole("button", { name: "Edit mode" }));
    // The existing agent step shows its agent's name once the project's agents load.
    expect(await within(getStepCards()[1]).findByText("PM Agent")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Add" }));
    expect(screen.getByLabelText(/Step name/)).toHaveValue("New agent step");

    await user.click(screen.getByRole("combobox", { name: /Select an agent/ }));
    await user.click(await screen.findByRole("option", { name: /BA Agent/ }));
    expect(within(getStepCards()[2]).getByText("BA Agent")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Sprint Summary saved.")).toBeVisible();
    expect(savedSteps[2]).toMatchObject({ type: "agent", agentId: "agent-ba", agentName: null });
    // An unchanged step sends its stored agent name back as it was.
    expect(savedSteps[1]).toMatchObject({ agentName: "PM Agent" });
    server.events.removeAllListeners();
  });

  it("lets an agent step read from the earlier steps picked, not only the one before it", async () => {
    let savedSteps: Array<Record<string, unknown>> = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "PUT" && request.url.includes("/workflows/")) {
        const body = (await request.clone().json()) as { steps: Array<Record<string, unknown>> };
        savedSteps = body.steps;
      }
    });
    const { user } = renderApp("/workflows/workflow-sprint-summary");
    await screen.findByRole("heading", { name: "Sprint Summary" });
    await user.click(screen.getByRole("button", { name: "Edit mode" }));
    expect(await within(getStepCards()[1]).findByText("PM Agent")).toBeVisible();

    // Summarize Sprint (PM) → BA → QA: the QA step reads the BA step unless told otherwise.
    await user.click(within(getStepCards()[1]).getByRole("button"));
    await user.click(screen.getByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("combobox", { name: /Select an agent/ }));
    await user.click(await screen.findByRole("option", { name: /BA Agent/ }));
    await user.click(screen.getByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("combobox", { name: /Select an agent/ }));
    await user.click(await screen.findByRole("option", { name: /QA Agent/ }));

    const readsFrom = within(screen.getByRole("group", { name: "Reads from" }));
    const fromPm = readsFrom.getByRole("checkbox", { name: /Summarize Sprint · PM Agent/ });
    const fromBa = readsFrom.getByRole("checkbox", { name: /New agent step · BA Agent/ });
    expect(fromPm).not.toBeChecked();
    expect(fromBa).toBeChecked();

    await user.click(fromPm);
    await user.click(fromBa);
    expect(fromPm).toBeChecked();
    expect(fromBa).not.toBeChecked();

    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Sprint Summary saved.")).toBeVisible();
    expect(savedSteps[3].reads).toEqual(savedSteps[1].writes);
    // The BA step still reads the step before it, as before.
    expect(savedSteps[2].reads).toEqual(savedSteps[1].writes);
    server.events.removeAllListeners();
  });

  it("falls back to the step before it when no earlier step is picked", async () => {
    let savedSteps: Array<Record<string, unknown>> = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "PUT" && request.url.includes("/workflows/")) {
        const body = (await request.clone().json()) as { steps: Array<Record<string, unknown>> };
        savedSteps = body.steps;
      }
    });
    const { user } = renderApp("/workflows/workflow-sprint-summary");
    await screen.findByRole("heading", { name: "Sprint Summary" });
    await user.click(screen.getByRole("button", { name: "Edit mode" }));
    await user.click(within(getStepCards()[1]).getByRole("button"));
    await user.click(screen.getByRole("button", { name: "Add" }));

    const readsFrom = within(screen.getByRole("group", { name: "Reads from" }));
    await user.click(readsFrom.getByRole("checkbox", { name: /Summarize Sprint/ }));
    expect(
      readsFrom.getByText(
        /Nothing selected: this step reads the step before it \(Summarize Sprint/,
      ),
    ).toBeVisible();

    await user.click(screen.getByRole("combobox", { name: /Select an agent/ }));
    await user.click(await screen.findByRole("option", { name: /BA Agent/ }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Sprint Summary saved.")).toBeVisible();
    expect(savedSteps[2].reads).toEqual(savedSteps[1].writes);
    server.events.removeAllListeners();
  });

  it("changes the type to concurrent and runs agents in parallel within one step", async () => {
    let savedBody: { workflowTypeId: string; steps: Array<Record<string, unknown>> } | null = null;
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "PUT" && request.url.includes("/workflows/")) {
        savedBody = (await request.clone().json()) as typeof savedBody;
      }
    });
    const { user } = renderApp("/workflows/workflow-sprint-summary");
    await screen.findByRole("heading", { name: "Sprint Summary" });
    await user.click(screen.getByRole("button", { name: "Edit mode" }));

    // Only concurrent workflows can run agents in parallel.
    await user.click(within(getStepCards()[1]).getByRole("button"));
    expect(screen.getByRole("combobox", { name: /Select an agent/ })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Add parallel agent" })).not.toBeInTheDocument();
    const typeSelect = screen.getByRole("combobox", { name: /Workflow type/ });
    await waitFor(async () =>
      expect(await readOptionLabels(user, typeSelect)).toContainEqual(
        expect.stringMatching(/Concurrent/),
      ),
    );
    await chooseOption(user, typeSelect, "type-concurrent");
    expect(
      screen.getByText(/then Add parallel agent to run agents at the same time/),
    ).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Add parallel agent" }));
    expect(getStepCards()).toHaveLength(3);
    expect(within(getStepCards()[1]).getByText("2 agents in parallel")).toBeVisible();
    const parallelAgents = screen.getByRole("group", { name: "Agents running in parallel" });
    // An agent not picked yet can't run on its own.
    expect(
      within(parallelAgents).getByRole("button", { name: "Run separately (Agent 2)" }),
    ).toBeDisabled();
    await user.click(within(parallelAgents).getByRole("combobox", { name: /Agent 2/ }));
    // Agents the step already uses aren't offered again.
    expect(screen.queryByRole("option", { name: /PM Agent/ })).not.toBeInTheDocument();
    await user.click(await screen.findByRole("option", { name: /QA Agent/ }));
    // The agents stack one above another, each as its own card.
    const parallelStep = screen.getByRole("group", {
      name: "Summarize Sprint: 2 agents in parallel",
    });
    expect(
      within(parallelStep)
        .getAllByRole("button")
        .map((card) => card.textContent),
    ).toEqual([expect.stringContaining("PM Agent"), expect.stringContaining("QA Agent")]);
    expect(within(parallelStep).getByText("Parallel agent 2")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Sprint Summary saved.")).toBeVisible();
    const body = savedBody as unknown as {
      workflowTypeId: string;
      steps: Array<Record<string, unknown>>;
    };
    expect(body.workflowTypeId).toBe("type-concurrent");
    const [trigger, summarize, end] = body.steps;
    expect(body.steps).toHaveLength(3);
    expect(trigger).toMatchObject({ nextStepId: summarize.stepId, transitions: [] });
    expect(summarize).toMatchObject({
      objective: "Summarize Sprint",
      agentId: null,
      parallelAgentIds: ["agent-pm", "agent-qa"],
      nextStepId: end.stepId,
      transitions: [],
    });
    // Read back from the saved workflow, it's still one step with two agents.
    expect(within(getStepCards()[1]).getByText("2 agents in parallel")).toBeVisible();

    // Back to a sequential type: each agent gets its own step, one after another.
    await user.click(screen.getByRole("button", { name: "Edit mode" }));
    await chooseOption(
      user,
      screen.getByRole("combobox", { name: /Workflow type/ }),
      "type-sequential",
    );
    expect(screen.queryByText(/agents in parallel/)).not.toBeInTheDocument();
    expect(getStepCards()).toHaveLength(4);
    expect(within(getStepCards()[2]).getByText("Summarize Sprint")).toBeVisible();
    server.events.removeAllListeners();
  });

  it("runs a parallel agent separately in its own step, and removes agents", async () => {
    let savedSteps: Array<Record<string, unknown>> = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "PUT" && request.url.includes("/workflows/")) {
        savedSteps = ((await request.clone().json()) as { steps: Array<Record<string, unknown>> })
          .steps;
      }
    });
    const { user } = renderApp("/workflows/workflow-sprint-summary");
    await screen.findByRole("heading", { name: "Sprint Summary" });
    await user.click(screen.getByRole("button", { name: "Edit mode" }));
    const typeSelect = screen.getByRole("combobox", { name: /Workflow type/ });
    await waitFor(async () =>
      expect(await readOptionLabels(user, typeSelect)).toContainEqual(
        expect.stringMatching(/Concurrent/),
      ),
    );
    await chooseOption(user, typeSelect, "type-concurrent");

    // Summarize Sprint: PM ‖ QA ‖ Developer
    await user.click(within(getStepCards()[1]).getByRole("button"));
    const pickAgent = async (agentNumber: number, agentName: RegExp) => {
      await user.click(screen.getByRole("combobox", { name: new RegExp(`Agent ${agentNumber}`) }));
      await user.click(await screen.findByRole("option", { name: agentName }));
    };
    await user.click(screen.getByRole("button", { name: "Add parallel agent" }));
    await pickAgent(2, /QA Agent/);
    await user.click(screen.getByRole("button", { name: "Add parallel agent" }));
    await pickAgent(3, /Developer Agent/);
    expect(within(getStepCards()[1]).getByText("3 agents in parallel")).toBeVisible();

    // Moving the step moves all its agents together.
    expect(screen.getByRole("button", { name: "Move earlier" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Move later" })).toBeDisabled();

    // QA runs on its own in a new step right after, with the same name.
    await user.click(screen.getByRole("button", { name: "Run separately (Agent 2)" }));
    expect(getStepCards()).toHaveLength(4);
    expect(within(getStepCards()[1]).getByText("2 agents in parallel")).toBeVisible();
    expect(within(getStepCards()[2]).getByText("Summarize Sprint")).toBeVisible();
    expect(within(getStepCards()[2]).getByText("QA Agent")).toBeVisible();
    expect(within(getStepCards()[2]).getByRole("button")).toHaveAttribute("aria-pressed", "true");

    // There's no way to merge steps back together; agents are added to a step instead.
    expect(
      screen.queryByRole("button", { name: "Run with previous step" }),
    ).not.toBeInTheDocument();

    // Removing agents down to one makes it a single-agent step.
    await user.click(within(getStepCards()[1]).getAllByRole("button")[0]);
    await user.click(screen.getByRole("button", { name: "Remove agent 2" }));
    expect(screen.queryByText(/agents in parallel/)).not.toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: /Select an agent/ })).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Sprint Summary saved.")).toBeVisible();
    expect(savedSteps).toHaveLength(4);
    expect(savedSteps[1]).toMatchObject({
      objective: "Summarize Sprint",
      agentId: "agent-pm",
      parallelAgentIds: [],
      nextStepId: savedSteps[2].stepId,
    });
    expect(savedSteps[2]).toMatchObject({
      objective: "Summarize Sprint",
      agentId: "agent-qa",
      parallelAgentIds: [],
    });
    server.events.removeAllListeners();
  });

  describe("output variable", () => {
    const OUTPUT_VARIABLE_LABEL = "Output variable";

    function recordSavedSteps() {
      const saved: { steps: Array<Record<string, unknown>> } = { steps: [] };
      server.events.on("request:start", async ({ request }) => {
        if (request.method === "PUT" && request.url.includes("/workflows/")) {
          const body = (await request.clone().json()) as { steps: Array<Record<string, unknown>> };
          saved.steps = body.steps;
        }
      });
      return saved;
    }

    afterEach(() => server.events.removeAllListeners());

    it("is offered for agent steps and not for steps without a reply to store", async () => {
      const { user } = renderApp("/workflows/workflow-prd-to-backlog");
      await screen.findByRole("heading", { name: "PRD to Backlog" });
      await user.click(screen.getByRole("button", { name: "Edit mode" }));

      await user.click(within(getStepCards()[1]).getByRole("button"));
      expect(screen.getByLabelText(OUTPUT_VARIABLE_LABEL)).toHaveValue("");
      expect(
        screen.getByText(
          /The workflow variable that receives this step's reply; the next step reads it\./,
        ),
      ).toBeVisible();

      await user.click(within(getStepCards()[2]).getByRole("button"));
      expect(screen.queryByLabelText(OUTPUT_VARIABLE_LABEL)).not.toBeInTheDocument();
    });

    it("rejects invalid names and blocks the save", async () => {
      const saved = recordSavedSteps();
      const { user } = renderApp("/workflows/workflow-sprint-summary");
      await screen.findByRole("heading", { name: "Sprint Summary" });
      await user.click(screen.getByRole("button", { name: "Edit mode" }));
      await user.click(within(getStepCards()[1]).getByRole("button"));

      const outputVariableInput = screen.getByLabelText(OUTPUT_VARIABLE_LABEL);
      await user.type(outputVariableInput, "1st answer");
      expect(outputVariableInput).toBeInvalid();
      expect(
        screen.getByText(
          "Start with a letter or underscore, then use only letters, numbers or underscores.",
        ),
      ).toBeVisible();

      await user.click(screen.getByRole("button", { name: "Save" }));
      expect(await screen.findByText("Fix the output variable before saving.")).toBeVisible();
      expect(saved.steps).toEqual([]);

      await user.clear(outputVariableInput);
      expect(outputVariableInput).toBeValid();
    });

    it("sends the name as the step's writes and shows it again after saving", async () => {
      const saved = recordSavedSteps();
      const { user } = renderApp("/workflows/workflow-sprint-summary");
      await screen.findByRole("heading", { name: "Sprint Summary" });
      await user.click(screen.getByRole("button", { name: "Edit mode" }));
      await user.click(within(getStepCards()[1]).getByRole("button"));

      await user.type(screen.getByLabelText(OUTPUT_VARIABLE_LABEL), "answer");
      await user.click(screen.getByRole("button", { name: "Save" }));
      expect(await screen.findByText("Sprint Summary saved.")).toBeVisible();
      expect(saved.steps[1]).toMatchObject({ type: "agent", writes: ["answer"] });

      await user.click(screen.getByRole("button", { name: "Edit mode" }));
      await user.click(within(getStepCards()[1]).getByRole("button"));
      expect(screen.getByLabelText(OUTPUT_VARIABLE_LABEL)).toHaveValue("answer");
    });

    it("saves stored writes unchanged when the field is not touched", async () => {
      const saved = recordSavedSteps();
      const { user } = renderApp("/workflows/workflow-code-review");
      await screen.findByRole("heading", { name: "Code Review Flow" });
      await user.click(screen.getByRole("button", { name: "Edit mode" }));
      await user.click(within(getStepCards()[1]).getByRole("button"));
      expect(screen.getByLabelText(OUTPUT_VARIABLE_LABEL)).toHaveValue("review_findings");

      await user.type(screen.getByLabelText(/Step name/), " v2");
      await user.click(screen.getByRole("button", { name: "Save" }));
      expect(await screen.findByText("Code Review Flow saved.")).toBeVisible();
      expect(saved.steps[1]).toMatchObject({
        objective: "Code Analysis v2",
        writes: ["review_findings", "review_summary"],
      });
    });

    it("shows the error toast when saving fails, keeping the typed name", async () => {
      server.use(
        http.put(
          "*/api/projects/:projectId/workflows/:workflowId",
          () => new HttpResponse(null, { status: 500 }),
        ),
      );
      vi.spyOn(console, "error").mockImplementation(() => undefined);
      const { user } = renderApp("/workflows/workflow-sprint-summary");
      await screen.findByRole("heading", { name: "Sprint Summary" });
      await user.click(screen.getByRole("button", { name: "Edit mode" }));
      await user.click(within(getStepCards()[1]).getByRole("button"));

      await user.type(screen.getByLabelText(OUTPUT_VARIABLE_LABEL), "answer");
      await user.click(screen.getByRole("button", { name: "Save" }));
      expect(
        await screen.findByText("Something went wrong on our side. Please try again."),
      ).toBeVisible();
      expect(screen.getByLabelText(OUTPUT_VARIABLE_LABEL)).toHaveValue("answer");
    });
  });

  it("discards unsaved changes", async () => {
    const { user } = renderApp("/workflows/workflow-code-review");
    await screen.findByRole("heading", { name: "Code Review Flow" });

    await user.click(screen.getByRole("button", { name: "Edit mode" }));
    await user.click(within(getStepCards()[2]).getByRole("button"));
    await user.click(screen.getByRole("button", { name: "Remove step" }));
    expect(getStepCards()).toHaveLength(5);

    await user.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(getStepCards()).toHaveLength(6);
    expect(screen.getByRole("button", { name: "Discard changes" })).toBeDisabled();
  });
});

describe("Workflow details", () => {
  it("has only the Builder and Details tabs", async () => {
    renderApp("/workflows/workflow-prd-to-backlog?tab=runs");
    await screen.findByRole("heading", { name: "PRD to Backlog" });

    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Builder7",
      "Details",
    ]);
    // An old ?tab=runs link falls back to the builder.
    expect(screen.getByRole("tab", { name: /^Builder/ })).toHaveAttribute("aria-selected", "true");
  });

  it("shows only the name, description, status, token limit, nodes and version", async () => {
    const { user, router } = renderApp("/workflows/workflow-prd-to-backlog");
    await screen.findByRole("heading", { name: "PRD to Backlog" });

    await user.click(screen.getByRole("tab", { name: "Details" }));
    expect(router.state.location.search).toBe("?tab=details");
    const details = await screen.findByRole("region", { name: "Workflow details" });
    expect(
      within(details)
        .getAllByRole("term")
        .map((term) => term.textContent),
    ).toEqual(["Name", "Description", "Status", "Workflow Tokens", "Nodes", "Version"]);
    expect(within(details).getByText("200,000")).toBeVisible();
    expect(within(details).getByText("7")).toBeVisible();
    expect(within(details).getByText("v3")).toBeVisible();
    expect(screen.queryByRole("region", { name: "Version history" })).not.toBeInTheDocument();
  });

  it("edits the name and description on the Details tab, keeping the steps", async () => {
    let savedBody: Record<string, unknown> | null = null;
    let statusBody: Record<string, unknown> | null = null;
    server.events.on("request:start", async ({ request }) => {
      if (request.method !== "PUT") return;
      const body = (await request.clone().json()) as Record<string, unknown>;
      if (request.url.endsWith("/status")) statusBody = body;
      else savedBody = body;
    });
    const { user } = renderApp("/workflows/workflow-sprint-summary?tab=details");
    const details = await screen.findByRole("region", { name: "Workflow details" });

    await user.click(within(details).getByRole("button", { name: "Edit" }));
    const nameInput = within(details).getByLabelText(/Name/);
    expect(nameInput).toHaveValue("Sprint Summary");
    await user.clear(nameInput);
    await user.click(within(details).getByRole("button", { name: "Save" }));
    expect(within(details).getByText("Enter a workflow name.")).toBeVisible();

    // The page was opened directly, so the backend catches the duplicate name.
    await user.type(nameInput, "PRD to Backlog");
    await user.click(within(details).getByRole("button", { name: "Save" }));
    expect(
      await within(details).findByText("A workflow with this name already exists."),
    ).toBeVisible();

    // Cancel drops the edits.
    await user.click(within(details).getByRole("button", { name: "Cancel" }));
    expect(within(details).getByText("Sprint Summary")).toBeVisible();

    await user.click(within(details).getByRole("button", { name: "Edit" }));
    await user.clear(within(details).getByLabelText(/Name/));
    await user.type(within(details).getByLabelText(/Name/), "Sprint Health Summary");
    await user.clear(within(details).getByLabelText(/^Description/));
    await user.type(within(details).getByLabelText(/^Description/), "Weekly sprint health.");
    const statusSelect = within(details).getByRole("combobox", { name: /Status/ });
    expect(statusSelect).toHaveValue("Inactive");
    expect(await readOptionLabels(user, statusSelect)).toEqual(["Active", "Inactive"]);
    await chooseOption(user, statusSelect, "active");
    await user.click(within(details).getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Sprint Health Summary saved.")).toBeVisible();
    expect(screen.getByRole("heading", { name: "Sprint Health Summary" })).toBeVisible();
    expect(within(details).getByText("Weekly sprint health.")).toBeVisible();
    expect(within(details).getByText("Active")).toBeVisible();
    expect(statusBody).toEqual({ status: "Active" });
    expect(within(details).getByRole("button", { name: "Edit" })).toBeVisible();
    const body = savedBody as unknown as Record<string, unknown>;
    expect(body).toMatchObject({
      name: "Sprint Health Summary",
      description: "Weekly sprint health.",
      workflowTypeId: "type-sequential",
      entryStepId: "workflow-sprint-summary-step-1",
    });
    expect((body.steps as Array<Record<string, unknown>>).map((step) => step.objective)).toEqual([
      "Start",
      "Summarize Sprint",
      "End",
    ]);
    server.events.removeAllListeners();
  });

  /** The bodies of the workflow `PUT`s sent from here on (the status has its own endpoint). */
  function captureWorkflowSaves() {
    const savedBodies: Record<string, unknown>[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method !== "PUT" || request.url.endsWith("/status")) return;
      savedBodies.push((await request.clone().json()) as Record<string, unknown>);
    });
    return savedBodies;
  }

  async function openDetailsForEditing() {
    const { user } = renderApp("/workflows/workflow-sprint-summary?tab=details");
    const details = await screen.findByRole("region", { name: "Workflow details" });
    await user.click(within(details).getByRole("button", { name: "Edit" }));
    const tokensInput = within(details).getByLabelText(/^Workflow Tokens/);
    return { user, details, tokensInput };
  }

  it("saves a changed token limit as maxTokens, keeping the rest of the workflow", async () => {
    const savedBodies = captureWorkflowSaves();
    const { user, details, tokensInput } = await openDetailsForEditing();
    expect(tokensInput).toHaveValue("200000");

    // Changing only the limit is enough for the workflow to be saved.
    await user.clear(tokensInput);
    await user.type(tokensInput, "750000");
    await user.click(within(details).getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Sprint Summary saved.")).toBeVisible();
    expect(within(details).getByText("750,000")).toBeVisible();
    expect(savedBodies).toHaveLength(1);
    expect(savedBodies[0]).toMatchObject({
      name: "Sprint Summary",
      maxTokens: 750000,
      maxCost: 20,
      maxTurns: 50,
      maxToolCalls: 100,
    });
    expect(savedBodies[0].steps).toHaveLength(3);
    server.events.removeAllListeners();
  });

  it("keeps the changed token limit when the builder saves the steps", async () => {
    const savedBodies = captureWorkflowSaves();
    const { user, details, tokensInput } = await openDetailsForEditing();
    await user.clear(tokensInput);
    await user.type(tokensInput, "750000");
    await user.click(within(details).getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Sprint Summary saved.")).toBeVisible();

    await user.click(screen.getByRole("tab", { name: /^Builder/ }));
    await user.click(await screen.findByRole("button", { name: "Edit mode" }));
    const typeSelect = screen.getByRole("combobox", { name: /Workflow type/ });
    await waitFor(async () =>
      expect(await readOptionLabels(user, typeSelect)).toContainEqual(
        expect.stringMatching(/Concurrent/),
      ),
    );
    await chooseOption(user, typeSelect, "type-concurrent");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(savedBodies).toHaveLength(2));
    expect(savedBodies[1]).toMatchObject({
      workflowTypeId: "type-concurrent",
      maxTokens: 750000,
    });
    server.events.removeAllListeners();
  });

  it.each(["", "0", "-5", "1.5", "1e6", "200,000", "many"])(
    "does not save %j as a token limit",
    async (typedValue) => {
      const savedBodies = captureWorkflowSaves();
      const { user, details, tokensInput } = await openDetailsForEditing();

      await user.clear(tokensInput);
      if (typedValue) await user.type(tokensInput, typedValue);
      await user.click(within(details).getByRole("button", { name: "Save" }));

      expect(
        within(details).getByText("Enter a positive whole number of tokens, without commas."),
      ).toBeVisible();
      expect(savedBodies).toHaveLength(0);
      server.events.removeAllListeners();
    },
  );

  it("shows the backend's reason under the field when it rejects the token limit", async () => {
    server.use(
      http.put("*/api/projects/:projectId/workflows/:workflowId", () =>
        HttpResponse.json(
          { title: "Invalid", errors: { MaxTokens: ["The limit is above what is allowed."] } },
          { status: 422 },
        ),
      ),
    );
    const { user, details, tokensInput } = await openDetailsForEditing();

    await user.clear(tokensInput);
    await user.type(tokensInput, "999999999");
    await user.click(within(details).getByRole("button", { name: "Save" }));

    expect(await within(details).findByText("The limit is above what is allowed.")).toBeVisible();
    expect(tokensInput).toHaveValue("999999999");
  });

  it("shows a not-found state for an unknown workflow", async () => {
    renderApp("/workflows/workflow-does-not-exist");
    expect(await screen.findByText(/doesn’t exist or was deleted/)).toBeVisible();
  });
});
