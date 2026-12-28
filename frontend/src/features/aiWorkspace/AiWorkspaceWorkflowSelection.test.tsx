import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { chooseWorkflow } from "../../test/chooseWorkflow";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import { server } from "../../test/server";
import { ROUTING_FAILED_MESSAGE } from "./routing/routingCopy";
import { normalizeRoutingDecision } from "./routing/workflowRoutingApi";

// Auto mode and explicit selection, end to end through the workspace. The run itself is refused
// here, which leaves what was asked of the backend to look at.

const PROJECT_ID = "project-healthcare-claims";
const ROUTING_URL = "*/projects/:projectId/workflow-routing";
const RUNS_URL = "*/projects/:projectId/runs";
const WORKFLOWS_URL = "*/projects/:projectId/workflows";
const RUN_REFUSAL = "The workflow is not active.";

const WORKFLOWS = [
  { id: "wf-alpha", name: "Alpha", description: "Does alpha work", status: "active" },
  { id: "wf-beta", name: "Beta", description: "Does beta work", status: "active" },
];

function serveBackend(decide: () => Response) {
  const routingRequests: Record<string, unknown>[] = [];
  const startedRuns: { workflowId: string; instruction: string }[] = [];
  server.use(
    http.get(WORKFLOWS_URL, () => HttpResponse.json({ items: WORKFLOWS })),
    http.post(ROUTING_URL, async ({ request }) => {
      routingRequests.push((await request.json()) as Record<string, unknown>);
      return decide();
    }),
    http.post(RUNS_URL, async ({ request }) => {
      startedRuns.push((await request.json()) as { workflowId: string; instruction: string });
      return HttpResponse.json({ detail: RUN_REFUSAL }, { status: 409 });
    }),
  );
  return { routingRequests, startedRuns };
}

const matched = (workflowId: string, workflowName: string) => () =>
  HttpResponse.json({ outcome: "matched", workflowId, workflowName, reason: "It fits" });

async function renderWorkspace() {
  const rendered = renderApp("/ai-workspace");
  await screen.findByRole(
    "heading",
    { name: "AI Workspace", level: 1 },
    { timeout: FIRST_RENDER_TIMEOUT_MS },
  );
  await screen.findByRole("combobox", { name: "Workflow" });
  return rendered;
}

async function send(user: ReturnType<typeof renderApp>["user"], message: string) {
  const messageBox = screen.getByRole("textbox", { name: "Describe what you want to accomplish" });
  await user.click(messageBox);
  await user.paste(message);
  await user.click(screen.getByRole("button", { name: "Send" }));
}

const conversation = () => screen.getByRole("log", { name: "Conversation" });

describe("Auto mode", () => {
  it("asks which workflow fits, says which it chose and runs that one", async () => {
    const backend = serveBackend(matched("wf-beta", "Beta"));
    const { user } = await renderWorkspace();

    await send(user, "Please do the thing");

    expect(await within(conversation()).findByText("Auto selected “Beta”. It fits.")).toBeVisible();
    expect(await within(conversation()).findByText(RUN_REFUSAL)).toBeVisible();
    expect(backend.routingRequests).toEqual([
      { instruction: "Please do the thing", attachmentNames: [] },
    ]);
    expect(backend.startedRuns).toEqual([
      { workflowId: "wf-beta", instruction: "Please do the thing" },
    ]);

    // A follow-up tells the router which workflow handled the previous message.
    await send(user, "Shorter please");
    await screen.findByText("Shorter please");
    await expect.poll(() => backend.startedRuns.length).toBe(2);
    expect(backend.routingRequests[1]).toMatchObject({ previousWorkflowId: "wf-beta" });
  });

  it("runs nothing when no workflow fits, and Try again runs the one then chosen", async () => {
    const backend = serveBackend(() =>
      HttpResponse.json({ outcome: "no_match", reason: "Nothing here books travel" }),
    );
    const { user } = await renderWorkspace();

    await send(user, "Book a flight");

    expect(
      await within(conversation()).findByText(
        /None of this project's workflows fits that request\. Nothing here books travel\./,
      ),
    ).toBeVisible();
    expect(backend.startedRuns).toEqual([]);

    await chooseWorkflow(user, "Alpha");
    await user.click(screen.getByRole("button", { name: "Try again" }));

    await expect.poll(() => backend.startedRuns.length).toBe(1);
    expect(backend.startedRuns[0]).toEqual({
      workflowId: "wf-alpha",
      instruction: "Book a flight",
    });
    expect(backend.routingRequests).toHaveLength(1);
  });

  it("reports a failure to choose and offers to try again", async () => {
    const backend = serveBackend(() => new HttpResponse(null, { status: 503 }));
    const { user } = await renderWorkspace();

    await send(user, "Please do the thing");

    expect(await within(conversation()).findByText(ROUTING_FAILED_MESSAGE)).toBeVisible();
    expect(screen.getByRole("button", { name: "Try again" })).toBeEnabled();
    expect(backend.startedRuns).toEqual([]);
  });
});

describe("a workflow chosen in the selector", () => {
  it("runs exactly that workflow without asking Auto", async () => {
    const backend = serveBackend(matched("wf-beta", "Beta"));
    const { user } = await renderWorkspace();

    await chooseWorkflow(user, "Alpha");
    await send(user, "Please do the thing");

    await expect.poll(() => backend.startedRuns.length).toBe(1);
    expect(backend.startedRuns[0].workflowId).toBe("wf-alpha");
    expect(backend.routingRequests).toEqual([]);
    expect(screen.queryByText(/Auto selected/)).not.toBeInTheDocument();
  });

  it("offers only the active project's workflows that can run", async () => {
    server.use(
      http.get(WORKFLOWS_URL, ({ params }) =>
        HttpResponse.json({
          items:
            params.projectId === PROJECT_ID
              ? [...WORKFLOWS, { id: "wf-off", name: "Switched off", status: "inactive" }]
              : [],
        }),
      ),
    );
    const { user } = await renderWorkspace();

    await user.click(screen.getByRole("combobox", { name: "Workflow" }));

    await screen.findByRole("option", { name: /^Alpha/ });
    expect(screen.getAllByRole("option")).toHaveLength(3);
    expect(screen.queryByRole("option", { name: /^Switched off/ })).not.toBeInTheDocument();
  });
});

describe("normalizeRoutingDecision", () => {
  it("rejects a reply that names no outcome or no workflow", () => {
    expect(() => normalizeRoutingDecision({})).toThrow();
    expect(() => normalizeRoutingDecision({ outcome: "matched" })).toThrow();
    expect(normalizeRoutingDecision({ outcome: "no_workflows" })).toEqual({
      outcome: "no_workflows",
      reason: "",
    });
  });
});
