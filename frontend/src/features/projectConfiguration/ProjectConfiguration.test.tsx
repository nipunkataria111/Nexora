import { cleanup, screen, waitFor, within } from "@testing-library/react";
import { chooseOption, readOptionLabels } from "../../test/chooseOption";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { renderApp } from "../../test/renderApp";
import { createMockProject } from "../../test/mocks/projectsHandlers";
import { server } from "../../test/server";

async function findProjectsTable() {
  const table = await screen.findByRole("table", { name: "Projects" });
  await within(table).findByText("Healthcare Claims Platform");
  return table;
}

function getSectionPanel(sectionTitle: string) {
  return screen.getByRole("region", { name: sectionTitle });
}

/** Records the body of every non-GET request, for checking what was sent to the backend. */
function captureWrites() {
  const writes: Array<{ method: string; path: string; body: unknown }> = [];
  server.events.on("request:start", async ({ request }) => {
    if (request.method === "GET") return;
    const body = request.headers.get("Content-Type")?.includes("json")
      ? await request.clone().json()
      : null;
    writes.push({ method: request.method, path: new URL(request.url).pathname, body });
  });
  return writes;
}

describe("Project Configuration list", () => {
  it("shows projects with domain, manager and status", async () => {
    renderApp("/project-configuration");
    const table = await findProjectsTable();

    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual(["Project name", "Domain", "Project manager", "Status", "Actions"]);
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(9); // header + 8 per page
    expect(within(rows[1]).getByText("Healthcare")).toBeVisible();
    expect(within(rows[1]).getByText("Contoso Healthcare")).toBeVisible();
    // The manager's name comes from a per-row request.
    expect(await within(rows[1]).findByText("Sara Kim")).toBeVisible();
    expect(within(rows[1]).getByText("Active")).toBeVisible();
    expect(within(rows[3]).getByText("Inactive")).toBeVisible();
    expect(within(rows[8]).getByText("Archived")).toBeVisible();
    expect(screen.getByText("9 of 9 projects")).toBeVisible();
    expect(screen.getByText("Page 1 of 2")).toBeVisible();
  });

  it("reads each row's members once, not again when coming back to the list", async () => {
    const memberRequests: string[] = [];
    server.events.on("request:start", ({ request }) => {
      const { pathname } = new URL(request.url);
      if (request.method === "GET" && pathname.endsWith("/members")) memberRequests.push(pathname);
    });
    const { router } = renderApp("/project-configuration");
    const table = await findProjectsTable();
    await within(table).findByText("Sara Kim");
    await waitFor(() => expect(memberRequests).toHaveLength(8));

    await router.navigate("/workflows");
    await router.navigate("/project-configuration");
    expect(await within(await findProjectsTable()).findByText("Sara Kim")).toBeVisible();
    expect(memberRequests).toHaveLength(8);
    expect(new Set(memberRequests).size).toBe(8);
    server.events.removeAllListeners();
  });

  it("pages, filters by domain and status, and keeps state in the URL", async () => {
    const { user, router } = renderApp("/project-configuration");
    const table = await findProjectsTable();

    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await within(table).findByText("Retail Loyalty Hub")).toBeVisible();
    await waitFor(() => expect(router.state.location.search).toBe("?page=2"));

    await chooseOption(user, screen.getByRole("combobox", { name: "Filter by domain" }), "Banking");
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(4));
    await chooseOption(
      user,
      screen.getByRole("combobox", { name: "Filter by status" }),
      "archived",
    );
    expect(await within(table).findByText("Wealth Advisor Workbench")).toBeVisible();
    expect(within(table).getAllByRole("row")).toHaveLength(2);
    await waitFor(() =>
      expect(router.state.location.search).toBe("?domain=Banking&status=archived"),
    );
  });

  it("reads every page of GET /projects", async () => {
    const pageRequests: string[] = [];
    server.events.on("request:start", ({ request }) => {
      const url = new URL(request.url);
      if (url.pathname === "/api/projects") pageRequests.push(url.search);
    });
    server.use(
      http.get("*/api/projects", ({ request }) => {
        const offset = Number(new URL(request.url).searchParams.get("offset"));
        const items = offset === 0 ? [{ id: "p1", name: "First" }] : [{ id: "p2", name: "Second" }];
        return HttpResponse.json({ items, offset, limit: 1, total: 2 });
      }),
    );
    renderApp("/project-configuration");
    const table = await screen.findByRole("table", { name: "Projects" });
    expect(await within(table).findByText("Second")).toBeVisible();
    expect(pageRequests).toContain("?offset=100&limit=100");
    server.events.removeAllListeners();
  });

  it("shows an error state with retry when projects fail to load", async () => {
    server.use(
      http.get("*/api/projects", () => HttpResponse.json({ title: "down" }, { status: 503 })),
    );
    const { user } = renderApp("/project-configuration");

    const table = await screen.findByRole("table", { name: "Projects" });
    const alert = await within(table).findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side. Please try again.");

    server.resetHandlers();
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    await findProjectsTable();
  });

  it("sends signed-out users to sign-in", async () => {
    server.use(http.get("*/api/me", () => HttpResponse.json({}, { status: 401 })));
    const { router } = renderApp("/project-configuration");
    expect(await screen.findByRole("heading", { name: "Sign in to NEXORA" })).toBeVisible();
    expect(router.state.location.pathname).toBe("/sign-in");
  });
});

describe("Add Project", () => {
  it("validates, creates the project with its status and manager, and opens Configure", async () => {
    const writes = captureWrites();
    const { user, router } = renderApp("/project-configuration/new");
    await screen.findByRole("heading", { name: "Add Project" });
    // Tenants load from GET /tenants; the first is preselected, as in the design.
    const tenantSelect = await screen.findByLabelText(/Tenant/);
    await waitFor(() => expect(tenantSelect).toHaveValue("Contoso Healthcare"));

    await user.click(screen.getByRole("button", { name: "Create Project" }));
    expect(screen.getByText("Enter a project name.")).toBeVisible();
    expect(screen.getByText("Choose a domain.")).toBeVisible();

    await user.type(screen.getByLabelText(/Project Name/), "Claims Automation");
    await user.type(screen.getByLabelText(/Brief Description/), "Faster claims");
    await chooseOption(user, screen.getByLabelText(/Domain/), "Healthcare");
    await chooseOption(user, tenantSelect, "Contoso Healthcare");
    // Members are added on Configure, not here.
    expect(screen.queryByLabelText("Email address")).not.toBeInTheDocument();
    // The project manager picker lists approved users from GET /admin/users as Name (email).
    await user.click(screen.getByRole("combobox", { name: /Project manager/ }));
    expect(screen.queryByRole("option", { name: /New Joiner/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("option", { name: "Raj Patel (raj.patel@example.com)" }));
    await user.click(screen.getByRole("button", { name: "Create Project" }));

    await waitFor(() =>
      expect(router.state.location.pathname).toMatch(
        /^\/project-configuration\/claims-automation-[\w]+$/,
      ),
    );
    expect(await screen.findByRole("heading", { name: "Claims Automation" })).toBeVisible();
    expect(screen.getByRole("status")).toHaveTextContent("Project created");
    expect(
      writes.map(
        ({ method, path }) => `${method} ${path.replace(/claims-automation-\w+/, "{id}")}`,
      ),
    ).toEqual(["POST /api/projects", "PUT /api/projects/{id}/status"]);
    expect(writes[0].body).toMatchObject({
      name: "Claims Automation",
      description: "Faster claims",
      domainId: "7d1a0000-0000-4000-8000-000000000001",
      tenantId: "7e2b0000-0000-4000-8000-000000000001",
      projectManager: "raj.patel@example.com",
      workflows: [],
    });
    // The backend generates the id.
    expect(writes[0].body).not.toHaveProperty("id");
    expect(writes[1].body).toEqual({ status: "Active" });
    server.events.removeAllListeners();
  });

  it("finds the new project by name when the create response has no id", async () => {
    server.use(
      http.post("*/api/projects", async ({ request }) => {
        // Store it as the mock backend would, but answer with an empty body (undocumented response).
        createMockProject((await request.json()) as Record<string, unknown>);
        return new HttpResponse(null, { status: 200 });
      }),
    );
    const { user, router } = renderApp("/project-configuration/new");
    await user.type(await screen.findByLabelText(/Project Name/), "Quiet Launch");
    await chooseOption(user, await screen.findByLabelText(/Domain/), "Healthcare");
    await user.click(screen.getByRole("button", { name: "Create Project" }));

    await waitFor(() =>
      expect(router.state.location.pathname).toMatch(/^\/project-configuration\/quiet-launch-\w+$/),
    );
    expect(await screen.findByRole("heading", { name: "Quiet Launch" })).toBeVisible();
  });

  it("asks before discarding entered details", async () => {
    const { user, router } = renderApp("/project-configuration/new");
    await user.type(await screen.findByLabelText(/Project Name/), "Half-finished");
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    const dialog = await screen.findByRole("dialog", { name: "Discard this project?" });
    await user.click(within(dialog).getByRole("button", { name: "Discard" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/project-configuration"));
  });
});

describe("Configure project", () => {
  it("edits and saves the Details section, resending the other detail fields", async () => {
    const writes = captureWrites();
    const { user } = renderApp("/project-configuration/project-patient-portal");
    await screen.findByRole("heading", { name: "Patient Portal Modernization" });

    const details = getSectionPanel("Details");
    expect(within(details).getByText("No description provided.")).toBeVisible();
    await user.click(within(details).getByRole("button", { name: "Edit" }));
    await user.clear(screen.getByLabelText(/Project name/));
    await user.type(screen.getByLabelText(/Project name/), "Patient Portal 2.0");
    await user.type(screen.getByLabelText(/Description/), "Self-service portal.");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Details saved.")).toBeVisible();
    expect(await screen.findByRole("heading", { name: "Patient Portal 2.0" })).toBeVisible();
    expect(writes[0]).toMatchObject({
      method: "PUT",
      path: "/api/projects/project-patient-portal/details",
      body: {
        name: "Patient Portal 2.0",
        description: "Self-service portal.",
        domainId: "7d1a0000-0000-4000-8000-000000000001",
      },
    });
    server.events.removeAllListeners();
  });

  it("offers only Configure per row, and reads no workflows for the list", async () => {
    const workflowRequests: string[] = [];
    server.events.on("request:start", ({ request }) => {
      const { pathname } = new URL(request.url);
      if (pathname.endsWith("/workflows")) workflowRequests.push(pathname);
    });
    renderApp("/project-configuration");
    const table = await findProjectsTable();
    await within(table).findByText("Sara Kim");
    const firstRow = within(table).getAllByRole("row")[1];

    expect(
      within(firstRow)
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(["Configure"]);
    expect(workflowRequests).toEqual([]);
    server.events.removeAllListeners();
  });

  it("adds members (existing ones keep their person but can change role or be removed) and sets the project manager", async () => {
    const { user } = renderApp("/project-configuration/project-patient-portal?section=members");
    const members = await screen.findByRole("region", { name: "Members & functional roles" });
    expect(await within(members).findByText("Omar Haddad")).toBeVisible();

    await user.click(within(members).getByRole("button", { name: "Edit" }));
    // An existing member's role can change and they can be removed; who they are can't.
    expect(screen.getByRole("button", { name: "Remove omar.haddad@example.com" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Add member" }));
    // Members are picked from the approved users (GET /admin/users), shown as Name (email).
    const emailPickers = screen.getAllByRole("combobox", { name: /Email address/ });
    await user.click(emailPickers[emailPickers.length - 1]);
    // People already on the project, and users awaiting approval, aren't offered.
    expect(screen.queryByRole("option", { name: /Omar Haddad/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /New Joiner/ })).not.toBeInTheDocument();
    await user.click(await screen.findByRole("option", { name: "Mo Ali (mo.ali@example.com)" }));
    // Roles come from GET /admin/roles; a new member has none until one is picked.
    const roleSelects = screen.getAllByLabelText("Functional project role");
    const newRoleSelect = roleSelects[roleSelects.length - 1];
    expect(newRoleSelect).toHaveValue("Select a role");
    expect(await readOptionLabels(user, newRoleSelect)).toEqual([
      "Select a role",
      "Business Analyst",
      "Developer",
      "Product Owner",
      "Project Manager",
      "QA Engineer",
    ]);
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Choose a functional role.")).toBeVisible();
    await chooseOption(user, newRoleSelect, "QA Engineer");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Members & functional roles saved.")).toBeVisible();
    expect(await screen.findByText("Mo Ali")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Domain & PM" }));
    await user.click(screen.getByRole("button", { name: "Edit" }));
    await user.click(screen.getByRole("combobox", { name: /Project manager/ }));
    await user.click(screen.getByRole("option", { name: "Mo Ali (mo.ali@example.com)" }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Domain & PM saved.")).toBeVisible();
    expect(within(getSectionPanel("Domain & PM")).getByText("Mo Ali")).toBeVisible();
  });

  it("reuses the project it just loaded when going from Overview to Configure", async () => {
    const detailRequests: string[] = [];
    server.events.on("request:start", ({ request }) => {
      const { pathname } = new URL(request.url);
      if (pathname === "/api/projects/project-patient-portal") detailRequests.push(pathname);
    });
    const { user } = renderApp("/project-configuration/project-patient-portal/overview");
    await user.click(await screen.findByRole("button", { name: "Edit" }));

    expect(await screen.findByLabelText(/Project name/)).toHaveValue(
      "Patient Portal Modernization",
    );
    expect(detailRequests).toHaveLength(1);
    server.events.removeAllListeners();
  });

  it("says so when the backend has no functional roles", async () => {
    server.use(http.get("*/admin/roles", () => HttpResponse.json([])));
    const { user } = renderApp("/project-configuration/project-patient-portal?section=members");
    const members = await screen.findByRole("region", { name: "Members & functional roles" });
    await within(members).findByText("Omar Haddad");

    await user.click(within(members).getByRole("button", { name: "Edit" }));
    await user.click(screen.getByRole("button", { name: "Add member" }));
    const roleSelects = screen.getAllByLabelText("Functional project role");
    const newRoleSelect = roleSelects[roleSelects.length - 1];
    await waitFor(() => expect(newRoleSelect).toHaveValue("No roles available"));
    expect(newRoleSelect).toBeDisabled();
    expect(screen.getByText("No functional roles are set up yet.")).toBeVisible();
  });

  it("offers only Details, Domain & PM, Members and Phases, and no project picker", async () => {
    renderApp("/project-configuration/project-healthcare-claims");
    const nav = await screen.findByRole("navigation", { name: "Configuration sections" });

    expect(
      within(nav)
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(["Details", "Domain & PM", "Members & functional roles", "Phases"]);
    expect(screen.queryByRole("region", { name: "Project picker" })).not.toBeInTheDocument();
  });

  it("falls back to Details for a section the page no longer offers", async () => {
    renderApp("/project-configuration/project-healthcare-claims?section=workflows");

    expect(await screen.findByRole("region", { name: "Details" })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Workflow assignment" })).not.toBeInTheDocument();
  });

  it("switches projects from the top bar, keeping the section and the active project", async () => {
    const { user, router } = renderApp(
      "/project-configuration/project-healthcare-claims?section=members",
    );
    expect(await screen.findByRole("region", { name: "Members & functional roles" })).toBeVisible();

    await chooseOption(
      user,
      await screen.findByRole("combobox", { name: /^Project:/ }),
      "Fraud Detection Console",
    );
    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/project-configuration/project-fraud-detection"),
    );
    expect(router.state.location.search).toBe("?section=members");
    expect(screen.queryByRole("combobox", { name: /^Active project:/ })).not.toBeInTheDocument();
  });

  it("shows a not-found state for an unknown project", async () => {
    renderApp("/project-configuration/project-does-not-exist");
    expect(await screen.findByText(/doesn’t exist or was deleted/)).toBeVisible();
  });
});

describe("Project overview", () => {
  it("remembers the active project across a reload", async () => {
    const first = renderApp("/project-configuration/project-digital-banking/overview");
    await screen.findByRole("heading", { name: "Digital Banking Platform" });
    await first.user.click(screen.getByRole("button", { name: "Set as active project" }));
    expect(
      await screen.findByRole("combobox", { name: "Active project: Digital Banking Platform" }),
    ).toBeVisible();

    // A reload starts a fresh store; the choice comes back instead of the first project.
    cleanup();
    renderApp("/workflows");
    expect(
      await screen.findByRole("combobox", { name: "Active project: Digital Banking Platform" }),
    ).toBeVisible();
  });

  it("shows stats and details, sets the active project and archives", async () => {
    const { user } = renderApp("/project-configuration/project-digital-banking/overview");
    await screen.findByRole("heading", { name: "Digital Banking Platform" });
    const navigation = screen.getByRole("navigation", { name: "Main" });
    expect(within(navigation).getByRole("link", { name: "Project Configuration" })).toHaveAttribute(
      "aria-current",
      "page",
    );

    expect(screen.getByRole("button", { name: /Members\s*1\s*Assigned users/ })).toBeVisible();
    const details = screen.getByRole("region", { name: "Project details" });
    expect(within(details).getByText("David Chen")).toBeVisible();
    expect(within(details).getByText("Contoso Finance")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Set as active project" }));
    expect(
      await screen.findByText("Digital Banking Platform is now the active project."),
    ).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Archive" }));
    const dialog = await screen.findByRole("dialog", { name: "Archive project?" });
    await user.click(within(dialog).getByRole("button", { name: "Archive" }));
    expect(await screen.findByText("Digital Banking Platform was archived.")).toBeVisible();
    expect(screen.getByText("Archived")).toBeVisible();
  });

  it("lists the project's available agents and assigned workflows", async () => {
    const { user, router } = renderApp("/project-configuration/project-healthcare-claims/overview");
    await screen.findByRole("heading", { name: "Healthcare Claims Platform" });

    await user.click(screen.getByRole("tab", { name: /^Agents & workflows/ }));
    const openWorkflow = await screen.findByRole("button", { name: "Open PRD to Backlog" });
    const agents = await screen.findByRole("list", { name: "Available agents" });
    expect(await within(agents).findByText("PRD Analyst Agent")).toBeVisible();
    // only active agents are available: the backend refuses to run any other
    expect(within(agents).queryByText("PM Agent")).not.toBeInTheDocument();

    await user.click(openWorkflow);
    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/workflows/workflow-prd-to-backlog"),
    );
  });
});
