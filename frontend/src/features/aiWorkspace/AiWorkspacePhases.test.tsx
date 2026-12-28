import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { chooseOption, readOptionLabels } from "../../test/chooseOption";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import { server } from "../../test/server";

// The project's phases in the top bar: choosing one narrows the workflows on offer. The run itself is
// refused, which leaves what was asked of the backend to look at.

const PHASES_URL = "*/projects/:projectId/phases";
const RUNS_URL = "*/projects/:projectId/runs";
const ROUTING_URL = "*/projects/:projectId/workflow-routing";

const WORKFLOWS = [
  { id: "wf-alpha", name: "Alpha", description: "Does alpha work", status: "active" },
  { id: "wf-beta", name: "Beta", description: "Does beta work", status: "active" },
];

function workflow(workflowId: string, name: string) {
  return { workflowId, name };
}

function phase(id: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    name: id,
    description: "",
    position: 1,
    followsPrevious: true,
    canAccess: true,
    dependsOn: [],
    canDelete: true,
    rowVersion: 1,
    workflows: [],
    hiddenWorkflowCount: 0,
    ...extra,
  };
}

const PLAN = {
  editable: true,
  phases: [
    phase("Discovery", { workflows: [workflow("wf-alpha", "Alpha")] }),
    phase("Design", {
      position: 2,
      dependsOn: ["Discovery"],
      workflows: [workflow("wf-beta", "Beta")],
    }),
  ],
};

function serveBackend(plan: object = PLAN) {
  const writes: Array<{ path: string; body: Record<string, unknown> }> = [];
  async function record(request: Request) {
    writes.push({
      path: new URL(request.url).pathname.replace(/.*\/projects\/[^/]+/, ""),
      body: (await request.json()) as Record<string, unknown>,
    });
  }
  server.use(
    http.get("*/projects/:projectId/workflows", () => HttpResponse.json({ items: WORKFLOWS })),
    http.get(PHASES_URL, () => HttpResponse.json(plan)),
    http.post(RUNS_URL, async ({ request }) => {
      await record(request);
      return HttpResponse.json({ detail: "Not now." }, { status: 409 });
    }),
    http.post(ROUTING_URL, async ({ request }) => {
      await record(request);
      return HttpResponse.json({ outcome: "no_workflows", reason: "" });
    }),
  );
  return writes;
}

async function renderWorkspace() {
  const rendered = renderApp("/ai-workspace");
  await screen.findByRole("combobox", { name: "Workflow" }, { timeout: FIRST_RENDER_TIMEOUT_MS });
  return rendered;
}

async function send(user: ReturnType<typeof renderApp>["user"], message: string) {
  await user.click(screen.getByRole("textbox", { name: "Describe what you want to accomplish" }));
  await user.paste(message);
  await user.click(screen.getByRole("button", { name: "Send" }));
}

// The phases are chips in the top bar, beside the project switcher.
const phaseChip = (name: string) => screen.findByRole("button", { name });

describe("phases in the top bar", () => {
  it("offers only the chosen phase's workflows, and the run asks for the workflow alone", async () => {
    const writes = serveBackend();
    const { user } = await renderWorkspace();

    await user.click(await phaseChip("Discovery"));
    const selector = screen.getByRole("combobox", { name: "Workflow" });
    expect(await readOptionLabels(user, selector)).toEqual(["Auto", "Alpha"]);

    await chooseOption(user, selector, "Alpha");
    await send(user, "Research the market");
    await waitFor(() =>
      expect(writes).toEqual([
        {
          path: "/runs",
          body: { workflowId: "wf-alpha", instruction: "Research the market" },
        },
      ]),
    );
  });

  it("tells Auto mode which phase to choose in", async () => {
    const writes = serveBackend();
    const { user } = await renderWorkspace();

    await user.click(await phaseChip("Discovery"));
    await send(user, "Please continue");
    await waitFor(() =>
      expect(writes[0]).toMatchObject({
        path: "/workflow-routing",
        body: { phaseId: "Discovery" },
      }),
    );
  });

  it("shows every phase, and greys out the ones this person is not let into", async () => {
    const writes = serveBackend({
      editable: false,
      phases: [PLAN.phases[0], phase("Design", { position: 2, canAccess: false })],
    });
    const { user } = await renderWorkspace();

    const open = await phaseChip("Discovery");
    const closed = await phaseChip("Design");
    expect(open).toBeEnabled();
    expect(closed).toBeDisabled();
    expect(closed).toHaveAttribute("title", "You don't hold a role of this phase.");

    await user.click(closed);
    expect(closed).toHaveAttribute("aria-pressed", "false");
    await user.click(open);
    expect(open).toHaveAttribute("aria-pressed", "true");
    await user.click(open); // choosing it again goes back to every phase
    expect(open).toHaveAttribute("aria-pressed", "false");
    expect(writes).toEqual([]);
  });

  it("keeps the project and the phases out of the chat box", async () => {
    serveBackend();
    await renderWorkspace();
    await phaseChip("Discovery");

    const chatBox = screen
      .getByRole("textbox", { name: "Describe what you want to accomplish" })
      .closest("form");
    expect(chatBox).not.toBeNull();
    expect(
      within(chatBox as HTMLElement).queryByRole("button", { name: "Discovery" }),
    ).not.toBeInTheDocument();
    expect(within(chatBox as HTMLElement).queryByText("Project phase")).not.toBeInTheDocument();
  });

  it("adds nothing for a project without phases", async () => {
    serveBackend({ editable: false, phases: [] });
    await renderWorkspace();

    expect(screen.queryByRole("list", { name: "Project phases" })).not.toBeInTheDocument();
  });
});
