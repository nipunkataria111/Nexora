import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { chooseOption } from "../../test/chooseOption";
import { renderApp } from "../../test/renderApp";
import { server } from "../../test/server";
import { toPhaseColumns } from "./components/phaseLayout";
import type { PlanPhase } from "./types";

const PROJECT = "project-patient-portal";
const PHASES = `*/api/projects/${PROJECT}/phases`;
const PAGE = `/project-configuration/${PROJECT}?section=phases`;

function phase(id: string, position: number, extra: Partial<PlanPhase> = {}): PlanPhase {
  return {
    id,
    name: id,
    description: "",
    position,
    followsPrevious: true,
    roles: [{ id: "role-analyst", name: "Analyst", description: "" }],
    roleRestricted: true,
    canAccess: true,
    dependsOn: [],
    canDelete: true,
    rowVersion: 1,
    workflows: [],
    hiddenWorkflowCount: 0,
    ...extra,
  };
}

const DISCOVERY = phase("Discovery", 1);
const DESIGN = phase("Design", 2, { dependsOn: ["Discovery"] });

/** Serves `plan` and records every write (method, path, body, If-Match). */
function serve(plan: { editable: boolean; phases: PlanPhase[] }) {
  const writes: Array<{ method: string; path: string; body: unknown; ifMatch: string | null }> = [];
  async function record({ request }: { request: Request }) {
    writes.push({
      method: request.method,
      path: new URL(request.url).pathname.replace(/.*\/phases/, ""),
      body: request.method === "DELETE" ? null : await request.json(),
      ifMatch: request.headers.get("If-Match"),
    });
    return HttpResponse.json(plan);
  }
  server.use(
    http.get(PHASES, () => HttpResponse.json(plan)),
    http.get(`*/api/projects/${PROJECT}/workflows/role-options`, () =>
      HttpResponse.json({ items: [{ id: "role-analyst", name: "Analyst" }] }),
    ),
    http.post(PHASES, record),
    http.put(`${PHASES}/order`, record),
    http.put(`${PHASES}/:phaseId/status`, record),
    http.patch(`${PHASES}/:phaseId`, record),
    http.delete(`${PHASES}/:phaseId`, record),
  );
  return writes;
}

const card = (name: string) => screen.findByRole("button", { name: new RegExp(`\\d${name}`) });

describe("phase graph columns", () => {
  it("puts a phase after the latest one it depends on, and side-by-side phases together", () => {
    const columns = toPhaseColumns([
      phase("a", 1),
      phase("b", 2, { dependsOn: ["a"] }),
      phase("c", 3, { dependsOn: ["a"] }),
      phase("d", 4, { dependsOn: ["b", "c"] }),
      phase("e", 5),
    ]);
    expect(columns.map((column) => column.map((item) => item.id))).toEqual([
      ["a", "e"],
      ["b", "c"],
      ["d"],
    ]);
  });
});

describe("Project phases", () => {
  it("shows each phase with what it follows, and no state or start button", async () => {
    serve({ editable: true, phases: [DISCOVERY, DESIGN] });
    const { user } = renderApp(PAGE);

    expect(within(await card("Design")).getByText("After Discovery")).toBeVisible();
    expect(within(await card("Discovery")).getByText("First")).toBeVisible();
    await user.click(await card("Discovery"));
    const details = screen.getByRole("complementary", { name: "Phase Discovery" });
    expect(within(details).queryByRole("button", { name: "Start" })).not.toBeInTheDocument();
    expect(within(details).getByText("Analyst")).toBeVisible();
    expect(screen.queryByText("Not started")).not.toBeInTheDocument();
  });

  it("adds a phase in a chosen place, reorders and edits dependencies", async () => {
    const writes = serve({ editable: true, phases: [DISCOVERY, DESIGN] });
    const { user } = renderApp(PAGE);

    await user.click(await screen.findByRole("button", { name: "Add phase" }));
    const dialog = screen.getByRole("dialog", { name: "Add phase" });
    await user.type(within(dialog).getByLabelText(/Phase name/), "Research");
    await chooseOption(user, within(dialog).getByLabelText("Place"), "Before Design");
    await user.click(within(dialog).getByRole("button", { name: "Add phase" }));
    expect(await within(dialog).findByText("Choose at least one role.")).toBeInTheDocument();
    await user.click(await within(dialog).findByRole("combobox", { name: /Roles/ }));
    await user.click(await screen.findByRole("option", { name: /Analyst/ }));
    await user.keyboard("{Escape}");
    await user.click(within(dialog).getByRole("button", { name: "Add phase" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await user.click(await card("Design"));
    await user.click(screen.getByRole("button", { name: "Move earlier" }));
    await waitFor(() => expect(writes).toHaveLength(2));
    await user.click(screen.getByRole("button", { name: "Edit" }));
    await chooseOption(user, screen.getByLabelText("Follows"), "Phases I choose");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(writes).toHaveLength(3));

    expect(writes.map(({ method, path, body }) => ({ method, path, body }))).toEqual([
      {
        method: "POST",
        path: "",
        body: { name: "Research", description: "", roleIds: ["role-analyst"], position: 2 },
      },
      { method: "PUT", path: "/order", body: { phaseIds: ["Design", "Discovery"] } },
      {
        method: "PATCH",
        path: "/Design",
        body: {
          name: "Design",
          description: "",
          roleIds: ["role-analyst"],
          followsPrevious: false,
          dependsOn: ["Discovery"],
        },
      },
    ]);
  });

  it("deletes a phase only after confirmation", async () => {
    const writes = serve({ editable: true, phases: [DISCOVERY, DESIGN] });
    const { user } = renderApp(PAGE);

    await user.click(await card("Design"));
    await user.click(screen.getByRole("button", { name: "Delete phase" }));
    expect(writes).toEqual([]);
    const dialog = screen.getByRole("dialog", { name: "Delete phase?" });
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(writes).toMatchObject([{ method: "DELETE", path: "/Design" }]));
  });

  it("says why a change was refused", async () => {
    serve({ editable: true, phases: [DISCOVERY] });
    server.use(
      http.delete(`${PHASES}/:phaseId`, () =>
        HttpResponse.json(
          { status: 409, code: "conflict", detail: "Design still follows it." },
          { status: 409 },
        ),
      ),
    );
    const { user } = renderApp(PAGE);

    await user.click(await card("Discovery"));
    await user.click(screen.getByRole("button", { name: "Delete phase" }));
    await user.click(
      within(screen.getByRole("dialog", { name: "Delete phase?" })).getByRole("button", {
        name: "Delete",
      }),
    );
    expect(await screen.findByText(/Design still follows it/)).toBeVisible();
  });

  it("offers no changes when the plan is read-only", async () => {
    serve({ editable: false, phases: [{ ...DISCOVERY, canDelete: false }] });
    const { user } = renderApp(PAGE);

    await user.click(await card("Discovery"));
    const details = screen.getByRole("complementary", { name: "Phase Discovery" });
    expect(
      within(details)
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(["Close"]);
    expect(screen.queryByRole("button", { name: "Add phase" })).not.toBeInTheDocument();
    expect(await card("Discovery")).toHaveAttribute("draggable", "false");
  });
});

describe("Delete project", () => {
  it("deletes with the project's version and returns to the list", async () => {
    let ifMatch: string | null = null;
    server.use(
      http.get(`*/api/projects/${PROJECT}`, () =>
        HttpResponse.json(
          { id: PROJECT, name: "Patient Portal Modernization", status: "Active" },
          { headers: { ETag: '"4"' } },
        ),
      ),
      http.delete(`*/api/projects/${PROJECT}`, ({ request }) => {
        ifMatch = request.headers.get("If-Match");
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const { user, router } = renderApp(`/project-configuration/${PROJECT}`);

    await user.click(await screen.findByRole("button", { name: "Delete project" }));
    const dialog = screen.getByRole("dialog", { name: "Delete project?" });
    await user.click(within(dialog).getByRole("button", { name: "Delete project" }));

    await waitFor(() => expect(router.state.location.pathname).toBe("/project-configuration"));
    expect(ifMatch).toBe('"4"');
  });
});

describe("Add Project with phases", () => {
  async function fillProject(user: ReturnType<typeof renderApp>["user"]) {
    await user.type(await screen.findByLabelText(/Project Name/), "Phased Launch");
    await chooseOption(user, await screen.findByLabelText(/Domain/), "Healthcare");
  }

  /** Records what `POST /projects` was sent. */
  function captureCreate() {
    const bodies: Array<Record<string, unknown>> = [];
    server.use(
      http.get("*/api/project-creation/role-options", () =>
        HttpResponse.json({ items: [{ id: "role-analyst", name: "Analyst" }] }),
      ),
      http.post("*/api/projects", async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ status: 422 }, { status: 422 });
      }),
    );
    return bodies;
  }

  it("sends the phases in their order with the new project, ignoring blank rows", async () => {
    const bodies = captureCreate();
    const { user } = renderApp("/project-configuration/new");
    await fillProject(user);
    const add = screen.getByRole("button", { name: "Add phase" });
    await user.click(add);
    await user.type(screen.getByLabelText("Phase 1 name"), "Build");
    await user.click(add);
    await user.type(screen.getByLabelText("Phase 2 name"), "Discovery");
    await user.type(screen.getByLabelText("Phase 2 description"), "Learn");
    for (const row of [1, 2]) {
      await user.click(
        await screen.findByRole("combobox", { name: new RegExp(`Phase ${row} roles`) }),
      );
      await user.click(await screen.findByRole("option", { name: /Analyst/ }));
      await user.keyboard("{Escape}");
    }
    await user.click(add);
    await user.click(screen.getByRole("button", { name: "Move Discovery up" }));
    await user.click(screen.getByRole("button", { name: "Create Project" }));

    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0].phases).toEqual([
      { name: "Discovery", description: "Learn", roleIds: ["role-analyst"] },
      { name: "Build", description: "", roleIds: ["role-analyst"] },
    ]);
  });

  it("sends no phases field when none were added", async () => {
    const bodies = captureCreate();
    const { user } = renderApp("/project-configuration/new");
    await fillProject(user);
    await user.click(screen.getByRole("button", { name: "Create Project" }));

    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).not.toHaveProperty("phases");
  });

  it("asks for a different name before creating when two phases are alike", async () => {
    const bodies = captureCreate();
    const { user } = renderApp("/project-configuration/new");
    await fillProject(user);
    const add = screen.getByRole("button", { name: "Add phase" });
    await user.click(add);
    await user.type(screen.getByLabelText("Phase 1 name"), "Design");
    await user.click(add);
    await user.type(screen.getByLabelText("Phase 2 name"), "design");
    await user.click(screen.getByRole("button", { name: "Create Project" }));

    expect(await screen.findByText("This phase is already listed.")).toBeVisible();
    expect(bodies).toEqual([]);
  });
});

describe("Workflows of a phase", () => {
  const BOUND = phase("Discovery", 1, {
    workflows: [
      { workflowId: "wf-research", name: "Research" },
      { workflowId: "wf-brief", name: "Brief" },
    ],
  });

  it("shows how many workflows a phase holds and saves their order with the phase's version", async () => {
    const writes = serve({ editable: true, phases: [BOUND] });
    server.use(
      http.put(`${PHASES}/:phaseId/workflows`, async ({ request }) => {
        writes.push({
          method: "PUT",
          path: "/workflows",
          body: await request.json(),
          ifMatch: request.headers.get("If-Match"),
        });
        return HttpResponse.json({ editable: true, phases: [BOUND] });
      }),
    );
    const { user } = renderApp(PAGE);

    expect(within(await card("Discovery")).getByText("2 workflows")).toBeVisible();
    await user.click(await card("Discovery"));
    expect(screen.queryByRole("checkbox", { name: /is required/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Move Brief up" }));

    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes.map(({ body, ifMatch }) => ({ body, ifMatch }))).toEqual([
      { ifMatch: '"1"', body: { workflowIds: ["wf-brief", "wf-research"] } },
    ]);
  });
});
