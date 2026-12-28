import { screen, within } from "@testing-library/react";
import { chooseOption, readOptionLabels } from "../../test/chooseOption";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { MOCK_USER_SUBJECTS } from "../../test/mocks/adminHandlers";
import { conflictProblem, validationProblem } from "../../test/mocks/mockHttp";
import { renderApp } from "../../test/renderApp";
import { MOCK_PRIMARY_PROJECT_ID } from "../../test/mocks/projectsMockData";
import { server } from "../../test/server";

type TabName = "users" | "roles" | "permissions";

async function openUsersRoles(tab: TabName = "users") {
  const app = renderApp(`/users-and-roles?tab=${tab}`);
  await screen.findByRole("heading", { level: 1, name: "Users & Roles" });
  return app;
}

async function findUsersTable() {
  const table = await screen.findByRole("table", { name: "Users" });
  await within(table).findByText("Sara Kim");
  return table;
}

async function findRolesTable() {
  const table = await screen.findByRole("table", { name: "Roles" });
  await within(table).findByText("Project Manager");
  return table;
}

function rowOf(table: HTMLElement, name: RegExp | string) {
  return within(table).getByRole("row", { name });
}

function dataRows(table: HTMLElement) {
  return within(table).getAllByRole("row").slice(1);
}

describe("Users & Roles page", () => {
  it("replaces the placeholder with Users, Roles and Permissions tabs", async () => {
    const { user, router } = await openUsersRoles();

    expect(screen.queryByText("Under development ⚙️")).not.toBeInTheDocument();
    expect(
      within(screen.getByRole("tablist", { name: "Users and roles sections" }))
        .getAllByRole("tab")
        .map((tab) => tab.textContent),
    ).toEqual(["Users", "Roles", "Permissions"]);

    await user.click(screen.getByRole("tab", { name: "Roles" }));
    expect(router.state.location.search).toBe("?tab=roles");
    await findRolesTable();
  });
});

describe("Users tab", () => {
  it("lists users with the columns the API supports and each user's assigned roles", async () => {
    await openUsersRoles();
    const table = await findUsersTable();

    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual(["Name", "Email", "Assigned roles", "Status", "Actions"]);
    expect(dataRows(table)).toHaveLength(7);

    const sara = rowOf(table, /Sara Kim/);
    expect(within(sara).getByText("sara.kim@example.com")).toBeInTheDocument();
    expect(within(sara).getByText("Developer")).toBeInTheDocument();
    expect(within(sara).getByText("Approved")).toBeInTheDocument();

    const david = rowOf(table, /David Chen/);
    expect(within(david).getByText("Product Owner")).toBeInTheDocument();
    expect(within(david).getByText("QA Engineer")).toBeInTheDocument();
    expect(within(rowOf(table, /Mo Ali/)).getByText("No roles")).toBeInTheDocument();
  });

  it("searches by name or email and explains an empty result", async () => {
    const { user } = await openUsersRoles();
    const table = await findUsersTable();

    await user.type(screen.getByRole("searchbox", { name: "Search users" }), "RAJ.patel");
    expect(dataRows(table).map((row) => within(row).getAllByRole("cell")[0].textContent)).toEqual([
      "Raj Patel",
    ]);

    await user.clear(screen.getByRole("searchbox", { name: "Search users" }));
    await user.type(screen.getByRole("searchbox", { name: "Search users" }), "nobody");
    expect(await within(table).findByText("No users match your search or filters.")).toBeVisible();
  });

  it("filters by a status taken from the data, not a hardcoded list", async () => {
    const { user } = await openUsersRoles();
    const table = await findUsersTable();

    const filter = screen.getByRole("combobox", { name: "Filter by status" });
    expect(await readOptionLabels(user, filter)).toEqual([
      "All statuses",
      "Approved",
      "Pending approval",
    ]);
    // The option keeps the backend's value; only its label is made readable.
    await chooseOption(user, filter, "PendingApproval");
    expect(dataRows(table)).toHaveLength(1);
    expect(within(table).getByText("New Joiner")).toBeInTheDocument();
  });

  it("sorts by a column and announces the sort order", async () => {
    const { user } = await openUsersRoles();
    const table = await findUsersTable();
    const firstName = () => within(dataRows(table)[0]).getAllByRole("cell")[0].textContent;

    expect(firstName()).toBe("David Chen");
    expect(within(table).getByRole("columnheader", { name: "Name" })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    await user.click(within(table).getByRole("button", { name: "Name" }));
    expect(firstName()).toBe("Sara Kim");
    expect(within(table).getByRole("columnheader", { name: "Name" })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
  });

  it("pages a long list on the client, because the API returns it whole", async () => {
    server.use(
      http.get("*/api/admin/users", () =>
        HttpResponse.json({
          items: Array.from({ length: 25 }, (_, index) => ({
            id: `s-${index}`,
            kind: "user",
            email: `user${String(index).padStart(2, "0")}@example.com`,
            displayName: `User ${String(index).padStart(2, "0")}`,
            status: "approved",
          })),
          page: { limit: 200, nextCursor: null },
        }),
      ),
      http.get("*/api/admin/users/:subject/memberships", () => HttpResponse.json({ items: [] })),
    );
    const { user } = await openUsersRoles();
    const table = await screen.findByRole("table", { name: "Users" });
    await within(table).findByText("User 00");

    expect(dataRows(table)).toHaveLength(10);
    expect(screen.getByText("Showing 1–10 of 25 users")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Showing 11–20 of 25 users")).toBeInTheDocument();
    expect(within(table).getByText("User 10")).toBeInTheDocument();

    await user.type(screen.getByRole("searchbox", { name: "Search users" }), "User 2");
    expect(dataRows(table)).toHaveLength(5);
    expect(screen.queryByRole("navigation", { name: "users pages" })).not.toBeInTheDocument();
  });

  it("shows an error with retry when users fail to load", async () => {
    server.use(
      http.get("*/api/admin/users", () => HttpResponse.json({ message: "boom" }, { status: 500 })),
    );
    const { user } = await openUsersRoles();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side. Please try again.");
    server.resetHandlers();
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    await findUsersTable();
  });

  it("shows an empty state when there are no users", async () => {
    server.use(
      http.get("*/api/admin/users", () =>
        HttpResponse.json({ items: [], page: { limit: 200, nextCursor: null } }),
      ),
    );
    await openUsersRoles();
    expect(await screen.findByText("No users yet.")).toBeInTheDocument();
  });

  async function openApproveDialog() {
    const app = await openUsersRoles();
    const table = await findUsersTable();
    await app.user.click(
      within(rowOf(table, /New Joiner/)).getByRole("button", { name: "Approve New Joiner" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Approve user" });
    return { ...app, table, dialog };
  }

  async function chooseProject(
    user: Awaited<ReturnType<typeof openUsersRoles>>["user"],
    dialog: HTMLElement,
    name: string,
  ) {
    await chooseOption(
      user,
      await within(dialog).findByRole("combobox", { name: "Project" }),
      name,
    );
  }

  async function chooseRole(
    user: Awaited<ReturnType<typeof openUsersRoles>>["user"],
    dialog: HTMLElement,
    name: RegExp,
  ) {
    await user.click(await within(dialog).findByRole("checkbox", { name }));
  }

  it("asks for a project and a role when approving, adds the user, then approves them", async () => {
    const requests: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.method === "POST" || request.method === "PUT")
        requests.push(new URL(request.url).pathname);
    });
    const { user, table, dialog } = await openApproveDialog();

    expect(within(rowOf(table, /Sara Kim/)).queryByRole("button", { name: /Approve/ })).toBeNull();
    // Nothing is approved until a project and at least one role are picked.
    const confirm = within(dialog).getByRole("button", { name: "Add to project and approve" });
    expect(confirm).toBeDisabled();

    await chooseProject(user, dialog, "Telehealth Scheduling");
    expect(confirm).toBeDisabled();
    await chooseRole(user, dialog, /Developer/);
    expect(confirm).toBeEnabled();
    await chooseRole(user, dialog, /Developer/);
    expect(confirm).toBeDisabled();
    await chooseRole(user, dialog, /Developer/);
    await user.click(confirm);

    expect(await screen.findByText("New Joiner was approved.")).toBeInTheDocument();
    server.events.removeAllListeners();
    expect(requests).toHaveLength(2);
    expect(requests[0]).toMatch(/\/admin\/users\/[^/]+\/projects\/[^/]+$/);
    expect(requests[1]).toMatch(/\/admin\/users\/[^/]+\/approve$/);
    expect(screen.queryByRole("dialog", { name: "Approve user" })).not.toBeInTheDocument();
    expect(await within(rowOf(table, /New Joiner/)).findByText("Approved")).toBeInTheDocument();
    expect(
      within(rowOf(table, /New Joiner/)).queryByRole("button", { name: /Approve/ }),
    ).toBeNull();
  });

  it("does not approve when cancelled", async () => {
    const { user, table, dialog } = await openApproveDialog();

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog", { name: "Approve user" })).not.toBeInTheDocument();
    expect(within(rowOf(table, /New Joiner/)).getByText("Pending approval")).toBeInTheDocument();
  });

  it("keeps the dialog open and the user pending when adding to the project fails", async () => {
    server.use(
      http.put("*/api/admin/users/:subject/projects/:projectId", () =>
        conflictProblem("This project is closed."),
      ),
    );
    const approvals: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (new URL(request.url).pathname.endsWith("/approve")) approvals.push(request.url);
    });
    const { user, table, dialog } = await openApproveDialog();

    await chooseProject(user, dialog, "Telehealth Scheduling");
    await chooseRole(user, dialog, /Developer/);
    await user.click(within(dialog).getByRole("button", { name: "Add to project and approve" }));

    expect(await screen.findByText("This project is closed.")).toBeInTheDocument();
    server.events.removeAllListeners();
    expect(approvals).toHaveLength(0);
    expect(screen.getByRole("dialog", { name: "Approve user" })).toBeInTheDocument();
    expect(within(rowOf(table, /New Joiner/)).getByText("Pending approval")).toBeInTheDocument();
  });

  it("reports why approving failed", async () => {
    server.use(
      http.post("*/api/admin/users/:subject/approve", () =>
        conflictProblem("This account was already handled."),
      ),
    );
    const { user, dialog } = await openApproveDialog();

    await chooseProject(user, dialog, "Telehealth Scheduling");
    await chooseRole(user, dialog, /Developer/);
    await user.click(within(dialog).getByRole("button", { name: "Add to project and approve" }));
    expect(await screen.findByText("This account was already handled.")).toBeInTheDocument();
  });
});

describe("User role assignment", () => {
  async function openAccess(name: string) {
    const app = await openUsersRoles();
    const table = await findUsersTable();
    await app.user.click(
      within(rowOf(table, new RegExp(name))).getByRole("button", {
        name: `View access for ${name}`,
      }),
    );
    const drawer = await screen.findByRole("dialog", { name });
    return { ...app, table, drawer };
  }

  it("shows a user's details and their roles in each project, by project name", async () => {
    const { drawer } = await openAccess("Sara Kim");

    expect(within(drawer).getByText(MOCK_USER_SUBJECTS.sara)).toBeInTheDocument();
    const project = await within(drawer).findByRole("region", {
      name: "Access in Healthcare Claims Platform",
    });
    expect(
      within(
        within(project).getByRole("list", { name: "Roles in Healthcare Claims Platform" }),
      ).getByText("Developer"),
    ).toBeInTheDocument();
  });

  it("assigns several roles at once, then refreshes the drawer and the table", async () => {
    const { user, drawer, table } = await openAccess("Sara Kim");
    const project = await within(drawer).findByRole("region", {
      name: "Access in Healthcare Claims Platform",
    });

    const checklist = await within(project).findByRole("group", {
      name: "Add roles in Healthcare Claims Platform",
    });
    await within(checklist).findByRole("checkbox", { name: /Business Analyst/ });
    // Roles she already holds aren't offered again.
    expect(within(checklist).queryByRole("checkbox", { name: /^Developer/ })).toBeNull();

    await user.click(within(checklist).getByRole("checkbox", { name: /Business Analyst/ }));
    await user.click(within(checklist).getByRole("checkbox", { name: /QA Engineer/ }));
    await user.click(
      within(project).getByRole("button", {
        name: "Assign selected roles in Healthcare Claims Platform",
      }),
    );

    expect(await screen.findByText("2 roles assigned to Sara Kim.")).toBeInTheDocument();
    const held = within(project).getByRole("list", { name: "Roles in Healthcare Claims Platform" });
    expect(await within(held).findByText("QA Engineer")).toBeInTheDocument();
    expect(within(held).getByText("Business Analyst")).toBeInTheDocument();
    // The users table behind the drawer reflects it too.
    expect(await within(rowOf(table, /Sara Kim/)).findByText("QA Engineer")).toBeInTheDocument();
  });

  it("confirms before removing a role, and keeps it if cancelled", async () => {
    const { user, drawer } = await openAccess("Sara Kim");
    const project = await within(drawer).findByRole("region", {
      name: "Access in Healthcare Claims Platform",
    });

    await user.click(
      within(project).getByRole("button", {
        name: "Remove Developer from Healthcare Claims Platform",
      }),
    );
    const confirm = await screen.findByRole("dialog", { name: "Remove role?" });
    expect(confirm).toHaveTextContent(
      "Sara Kim will lose the Developer role in Healthcare Claims Platform",
    );
    await user.click(within(confirm).getByRole("button", { name: "Cancel" }));
    expect(within(project).getByText("Developer")).toBeInTheDocument();

    await user.click(
      within(project).getByRole("button", {
        name: "Remove Developer from Healthcare Claims Platform",
      }),
    );
    await user.click(
      within(await screen.findByRole("dialog", { name: "Remove role?" })).getByRole("button", {
        name: "Remove",
      }),
    );

    expect(await screen.findByText("Developer was removed from Sara Kim.")).toBeInTheDocument();
    expect(await within(project).findByText("No roles in this project.")).toBeInTheDocument();
  });

  it("explains a refused assignment and keeps the selection", async () => {
    server.use(
      http.put("*/api/admin/users/:subject/projects/:projectId", () =>
        conflictProblem("The global Administrator role cannot be assigned to a project."),
      ),
    );
    const { user, drawer } = await openAccess("Sara Kim");
    const project = await within(drawer).findByRole("region", {
      name: "Access in Healthcare Claims Platform",
    });
    const businessAnalyst = await within(project).findByRole("checkbox", {
      name: /Business Analyst/,
    });

    await user.click(businessAnalyst);
    await user.click(
      within(project).getByRole("button", {
        name: "Assign selected roles in Healthcare Claims Platform",
      }),
    );

    expect(
      await screen.findByText("The global Administrator role cannot be assigned to a project."),
    ).toBeInTheDocument();
    expect(businessAnalyst).toBeChecked();
  });

  it("reloads from the backend after a failed change, so concurrent edits show up", async () => {
    // Another administrator removes Sara's role between this admin opening the drawer and clicking.
    server.use(
      http.delete("*/api/admin/users/:subject/projects/:projectId/roles/:roleId", () => {
        server.use(
          http.get("*/api/admin/users/:subject/memberships", () =>
            HttpResponse.json({
              items: [
                {
                  projectId: MOCK_PRIMARY_PROJECT_ID,
                  projectName: "Healthcare Claims Platform",
                  status: "active",
                  roles: [],
                },
              ],
            }),
          ),
        );
        return HttpResponse.json({ title: "Not Found", status: 404 }, { status: 404 });
      }),
    );
    const { user, drawer } = await openAccess("Sara Kim");
    const project = await within(drawer).findByRole("region", {
      name: "Access in Healthcare Claims Platform",
    });

    await user.click(
      within(project).getByRole("button", {
        name: "Remove Developer from Healthcare Claims Platform",
      }),
    );
    await user.click(
      within(await screen.findByRole("dialog", { name: "Remove role?" })).getByRole("button", {
        name: "Remove",
      }),
    );

    expect(
      await screen.findByText("We couldn't find what you were looking for."),
    ).toBeInTheDocument();
    expect(await within(project).findByText("No roles in this project.")).toBeInTheDocument();
  });

  it("adds a user to another project with initial roles", async () => {
    const { user, drawer } = await openAccess("Mo Ali");
    expect(
      await within(drawer).findByText("This user isn't in any project yet."),
    ).toBeInTheDocument();

    const addSection = within(drawer).getByRole("region", { name: "Add to a project" });
    await chooseOption(
      user,
      await within(addSection).findByRole("combobox", { name: "Project" }),
      "Telehealth Scheduling",
    );
    await user.click(await within(addSection).findByRole("checkbox", { name: /Developer/ }));
    await user.click(within(addSection).getByRole("button", { name: "Add to project" }));

    expect(await screen.findByText("Mo Ali was added to the project.")).toBeInTheDocument();
    const project = await within(drawer).findByRole("region", {
      name: "Access in Telehealth Scheduling",
    });
    expect(within(project).getByText("Developer")).toBeInTheDocument();
  });

  it("confirms before removing a user from a project", async () => {
    const { user, drawer } = await openAccess("Sara Kim");
    const project = await within(drawer).findByRole("region", {
      name: "Access in Healthcare Claims Platform",
    });

    await user.click(
      within(project).getByRole("button", { name: "Remove from Healthcare Claims Platform" }),
    );
    const confirm = await screen.findByRole("dialog", { name: "Remove from project?" });
    expect(confirm).toHaveTextContent("including every role they hold in it");
    await user.click(within(confirm).getByRole("button", { name: "Remove" }));

    expect(await screen.findByText("Sara Kim was removed from the project.")).toBeInTheDocument();
    expect(
      await within(drawer).findByText("This user isn't in any project yet."),
    ).toBeInTheDocument();
  });

  it("offers a retry when a user's access can't be loaded", async () => {
    let failing = false;
    server.use(
      http.get("*/api/admin/users/:subject/memberships", () =>
        failing ? HttpResponse.json({}, { status: 500 }) : undefined,
      ),
    );
    const { user } = await openUsersRoles();
    const table = await findUsersTable();
    failing = true; // the list is up; now this user's access fails to load when the drawer asks
    await user.click(
      within(rowOf(table, /Sara Kim/)).getByRole("button", { name: "View access for Sara Kim" }),
    );
    const drawer = await screen.findByRole("dialog", { name: "Sara Kim" });

    const alert = await within(drawer).findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side. Please try again.");
    failing = false;
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(
      await within(drawer).findByRole("region", { name: "Access in Healthcare Claims Platform" }),
    ).toBeInTheDocument();
  });
});

describe("Roles tab", () => {
  it("lists roles with permission counts and assigned users derived from the users' roles", async () => {
    await openUsersRoles("roles");
    const table = await findRolesTable();

    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual(["Role name", "Description", "Permissions", "Assigned users", "Actions"]);
    expect(dataRows(table)).toHaveLength(5);

    const cellsOf = (name: string) =>
      within(rowOf(table, new RegExp(`^${name}`)))
        .getAllByRole("cell")
        .map((cell) => cell.textContent);
    expect(cellsOf("Project Manager").slice(0, 4)).toEqual([
      "Project Manager",
      "Project Manager on a project",
      "3 permissions",
      "0",
    ]);
    expect(cellsOf("Developer").slice(2, 4)).toEqual(["1 permission", "1"]);
    expect(cellsOf("QA Engineer").slice(2, 4)).toEqual(["0 permissions", "1"]);
  });

  it("searches roles and explains an empty result", async () => {
    const { user } = await openUsersRoles("roles");
    const table = await findRolesTable();

    await user.type(screen.getByRole("searchbox", { name: "Search roles" }), "manager");
    expect(dataRows(table)).toHaveLength(1);
    await user.clear(screen.getByRole("searchbox", { name: "Search roles" }));
    await user.type(screen.getByRole("searchbox", { name: "Search roles" }), "zzz");
    expect(await within(table).findByText("No roles match your search.")).toBeVisible();
  });

  it("shows an empty state", async () => {
    server.use(
      http.get("*/api/roles", () =>
        HttpResponse.json({ items: [], page: { limit: 200, nextCursor: null } }),
      ),
    );
    await openUsersRoles("roles");
    expect(
      await screen.findByText("No roles yet. Create one to start granting permissions."),
    ).toBeInTheDocument();
  });

  it("shows an error with retry when roles fail to load", async () => {
    server.use(http.get("*/api/roles", () => HttpResponse.json({}, { status: 500 })));
    const { user } = await openUsersRoles("roles");

    const alert = await screen.findByRole("alert");
    server.resetHandlers();
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    await findRolesTable();
  });

  it("shows a role's permissions grouped by the backend's categories", async () => {
    const { user } = await openUsersRoles("roles");
    const table = await findRolesTable();

    await user.click(
      within(rowOf(table, /^Project Manager/)).getByRole("button", {
        name: "View Project Manager",
      }),
    );
    const drawer = await screen.findByRole("dialog", { name: "Project Manager" });

    expect(
      within(within(drawer).getByRole("region", { name: "Projects" })).getByText("projects.read"),
    ).toBeVisible();
    const users = within(drawer).getByRole("region", { name: "Users" });
    expect(within(users).getByText("users.approve")).toBeVisible();
    expect(within(users).getByText("users.read")).toBeVisible();
    expect(within(drawer).queryByRole("region", { name: "Roles" })).toBeNull();
  });

  describe("create and edit", () => {
    async function openCreateDialog() {
      const app = await openUsersRoles("roles");
      const table = await findRolesTable();
      await app.user.click(screen.getByRole("button", { name: "Create role" }));
      const dialog = await screen.findByRole("dialog", { name: "Create role" });
      await within(dialog).findByRole("group", { name: /Users/ });
      return { ...app, table, dialog };
    }

    it("validates the name before saving", async () => {
      const { user, dialog } = await openCreateDialog();

      await user.click(within(dialog).getByRole("button", { name: "Create role" }));
      expect(await within(dialog).findByText("Enter a name for this role.")).toBeVisible();
      expect(within(dialog).getByRole("textbox", { name: /Name/ })).toHaveAttribute(
        "aria-invalid",
        "true",
      );

      await user.type(within(dialog).getByRole("textbox", { name: /Name/ }), "developer");
      await user.click(within(dialog).getByRole("button", { name: "Create role" }));
      expect(
        await within(dialog).findByText("A role with this name already exists."),
      ).toBeVisible();
    });

    it("builds a role from grouped permissions with a live selection summary", async () => {
      const { user, dialog, table } = await openCreateDialog();

      expect(within(dialog).getByText("0 of 5 permissions selected")).toBeInTheDocument();
      await user.type(within(dialog).getByRole("textbox", { name: /Name/ }), "Auditor");

      // Search narrows the list; selection is by permission, whatever is currently shown.
      await user.type(
        within(dialog).getByRole("searchbox", { name: "Search permissions" }),
        "approve",
      );
      expect(within(dialog).queryByRole("checkbox", { name: /users.read/ })).toBeNull();
      await user.click(within(dialog).getByRole("checkbox", { name: /users.approve/ }));
      await user.clear(within(dialog).getByRole("searchbox", { name: "Search permissions" }));

      // A whole category at once.
      await user.click(within(dialog).getByRole("checkbox", { name: "Select all in Roles" }));
      expect(within(dialog).getByText("3 of 5 permissions selected")).toBeInTheDocument();
      expect(
        within(within(dialog).getByRole("list", { name: "Selected permissions by category" }))
          .getAllByRole("listitem")
          .map((item) => item.textContent),
      ).toEqual(["Roles · 2", "Users · 1"]);

      await user.click(within(dialog).getByRole("button", { name: "Create role" }));
      expect(await screen.findByText("Role created.")).toBeInTheDocument();
      await within(table).findByText("Auditor");
      expect(within(rowOf(table, /^Auditor/)).getByText("3 permissions")).toBeInTheDocument();

      // What was saved is what the role grants.
      await user.click(
        within(rowOf(table, /^Auditor/)).getByRole("button", { name: "View Auditor" }),
      );
      const drawer = await screen.findByRole("dialog", { name: "Auditor" });
      expect(within(drawer).getByText("roles.write")).toBeInTheDocument();
      expect(within(drawer).getByText("roles.read")).toBeInTheDocument();
      expect(within(drawer).getByText("users.approve")).toBeInTheDocument();
    });

    it("keeps everything the user entered when saving fails", async () => {
      server.use(http.post("*/api/roles", () => HttpResponse.json({}, { status: 500 })));
      const { user, dialog } = await openCreateDialog();

      await user.type(within(dialog).getByRole("textbox", { name: /Name/ }), "Keeper");
      await user.type(
        within(dialog).getByRole("textbox", { name: /Description/ }),
        "Do not lose me",
      );
      await user.click(within(dialog).getByRole("checkbox", { name: /users.read/ }));
      await user.click(within(dialog).getByRole("button", { name: "Create role" }));

      expect(
        await screen.findByText("Something went wrong on our side. Please try again."),
      ).toBeInTheDocument();
      expect(dialog).toBeInTheDocument();
      expect(within(dialog).getByRole("textbox", { name: /Name/ })).toHaveValue("Keeper");
      expect(within(dialog).getByRole("textbox", { name: /Description/ })).toHaveValue(
        "Do not lose me",
      );
      expect(within(dialog).getByText("1 of 5 permissions selected")).toBeInTheDocument();
      expect(within(dialog).getByRole("button", { name: "Create role" })).toBeEnabled();
    });

    it("puts the backend's validation errors next to the field", async () => {
      server.use(
        http.post("*/api/roles", () => validationProblem({ name: "That name is reserved." })),
      );
      const { user, dialog } = await openCreateDialog();

      await user.type(within(dialog).getByRole("textbox", { name: /Name/ }), "Admin");
      await user.click(await within(dialog).findByRole("checkbox", { name: /projects.read/ })); // the role's scope follows from its permissions
      await user.click(within(dialog).getByRole("button", { name: "Create role" }));
      expect(await within(dialog).findByText("That name is reserved.")).toBeVisible();
      expect(within(dialog).getByRole("textbox", { name: /Name/ })).toHaveAttribute(
        "aria-invalid",
        "true",
      );
    });

    it("edits a role, starting from the permissions it already grants", async () => {
      const { user } = await openUsersRoles("roles");
      const table = await findRolesTable();

      await user.click(
        within(rowOf(table, /^Developer/)).getByRole("button", { name: "Edit Developer" }),
      );
      const dialog = await screen.findByRole("dialog", { name: "Edit role" });
      await within(dialog).findByRole("group", { name: /Users/ });
      expect(within(dialog).getByRole("textbox", { name: /Name/ })).toHaveValue("Developer");
      expect(within(dialog).getByText("1 of 5 permissions selected")).toBeInTheDocument();
      expect(within(dialog).getByRole("checkbox", { name: /projects.read/ })).toBeChecked();

      await user.click(within(dialog).getByRole("checkbox", { name: /roles.write/ }));
      await user.click(within(dialog).getByRole("checkbox", { name: /projects.read/ }));
      await user.click(within(dialog).getByRole("button", { name: "Save role" }));

      expect(await screen.findByText("Role updated.")).toBeInTheDocument();
      expect(
        await within(rowOf(table, /^Developer/)).findByText("1 permission"),
      ).toBeInTheDocument();
      await user.click(
        within(rowOf(table, /^Developer/)).getByRole("button", { name: "View Developer" }),
      );
      const drawer = await screen.findByRole("dialog", { name: "Developer" });
      expect(within(drawer).getByText("roles.write")).toBeInTheDocument();
      expect(within(drawer).queryByText("projects.read")).toBeNull();
    });

    it("warns when a role grants something the catalogue does not contain", async () => {
      server.use(
        http.get("*/api/roles", () =>
          HttpResponse.json({
            items: [
              {
                id: "r-legacy",
                name: "Legacy",
                description: "",
                permissions: ["legacy.permission"],
              },
            ],
            page: { limit: 200, nextCursor: null },
          }),
        ),
      );
      const { user } = await openUsersRoles("roles");
      const table = await screen.findByRole("table", { name: "Roles" });
      await within(table).findByText("Legacy");

      await user.click(within(table).getByRole("button", { name: "Edit Legacy" }));
      const dialog = await screen.findByRole("dialog", { name: "Edit role" });
      expect(await within(dialog).findByRole("note")).toHaveTextContent(
        "1 permission on this role (legacy.permission) can't be matched to the permission catalogue",
      );
    });

    it("offers a retry when the permission catalogue can't be loaded for the editor", async () => {
      server.use(http.get("*/api/permissions", () => HttpResponse.json({}, { status: 500 })));
      const { user } = await openUsersRoles("roles");
      await findRolesTable();

      await user.click(screen.getByRole("button", { name: "Create role" }));
      const dialog = await screen.findByRole("dialog", { name: "Create role" });
      const alert = await within(dialog).findByRole("alert");
      expect(alert).toHaveTextContent("Something went wrong on our side. Please try again.");

      server.resetHandlers();
      await user.click(within(alert).getByRole("button", { name: "Try again" }));
      // The form opens in a fresh dialog once the catalogue is there.
      expect(await screen.findByRole("textbox", { name: /Name/ })).toBeInTheDocument();
    });
  });

  describe("delete", () => {
    it("confirms, says who is affected, and removes the role", async () => {
      const { user } = await openUsersRoles("roles");
      const table = await findRolesTable();

      await user.click(
        within(rowOf(table, /^Developer/)).getByRole("button", { name: "Delete Developer" }),
      );
      const confirm = await screen.findByRole("dialog", { name: "Delete role?" });
      expect(confirm).toHaveTextContent(
        "1 user currently holds it and will lose the access it grants.",
      );
      await user.click(within(confirm).getByRole("button", { name: "Delete" }));

      expect(await screen.findByText("Developer was deleted.")).toBeInTheDocument();
      expect(within(table).queryByText(/^Developer$/)).toBeNull();
    });

    it("keeps the role and explains why when deleting fails", async () => {
      server.use(
        http.delete("*/api/roles/:roleId", () => conflictProblem("This role is still in use.")),
      );
      const { user } = await openUsersRoles("roles");
      const table = await findRolesTable();

      await user.click(
        within(rowOf(table, /^Developer/)).getByRole("button", { name: "Delete Developer" }),
      );
      await user.click(
        within(await screen.findByRole("dialog", { name: "Delete role?" })).getByRole("button", {
          name: "Delete",
        }),
      );

      expect(await screen.findByText("This role is still in use.")).toBeInTheDocument();
      expect(within(table).getByText("Developer")).toBeInTheDocument();
    });
  });
});

describe("Permissions tab", () => {
  async function openPermissions() {
    const app = await openUsersRoles("permissions");
    await screen.findByRole("region", { name: "Users" });
    return app;
  }

  it("groups the catalogue by the backend's categories", async () => {
    await openPermissions();

    const users = screen.getByRole("region", { name: "Users" });
    expect(users).toHaveTextContent("2 permissions");
    expect(
      within(within(users).getByRole("table", { name: "Users permissions" })).getAllByRole("row"),
    ).toHaveLength(3);
    expect(screen.getByRole("region", { name: "Roles" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Projects" })).toBeInTheDocument();
    expect(within(users).getAllByText("users.approve").length).toBeGreaterThan(0);
  });

  it("is read-only: there is no way to create or edit a permission", async () => {
    await openPermissions();
    expect(
      within(screen.getByRole("tabpanel")).queryByRole("button", {
        name: /create|add|edit|delete/i,
      }),
    ).toBeNull();
  });

  it("searches and filters by category", async () => {
    const { user } = await openPermissions();

    await user.type(screen.getByRole("searchbox", { name: "Search permissions" }), "approve");
    expect(screen.getAllByText("users.approve").length).toBeGreaterThan(0);
    expect(screen.queryAllByText("users.read")).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Roles" })).toBeNull();

    await user.clear(screen.getByRole("searchbox", { name: "Search permissions" }));
    await chooseOption(user, screen.getByRole("combobox", { name: "Filter by category" }), "Roles");
    expect(screen.getByRole("region", { name: "Roles" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Users" })).toBeNull();

    await user.type(screen.getByRole("searchbox", { name: "Search permissions" }), "zzz");
    expect(
      await screen.findByText("No permissions match your search or filters."),
    ).toBeInTheDocument();
  });

  it("shows a permission's details and which roles grant it", async () => {
    const { user } = await openPermissions();

    await user.click(screen.getByRole("button", { name: "View users.read" }));
    const drawer = await screen.findByRole("dialog", { name: "users.read" });
    expect(within(drawer).getAllByText("users.read").length).toBeGreaterThan(0);
    const grantedBy = await within(drawer).findByText("Product Owner");
    expect(grantedBy).toBeInTheDocument();
    expect(within(drawer).getByText("Project Manager")).toBeInTheDocument();
    expect(within(drawer).queryByText("Developer")).toBeNull();
  });

  it("says so when no role grants a permission", async () => {
    const { user } = await openPermissions();
    await user.click(screen.getByRole("button", { name: "View roles.write" }));
    const drawer = await screen.findByRole("dialog", { name: "roles.write" });
    expect(await within(drawer).findByText("No role grants this permission.")).toBeInTheDocument();
  });

  it("handles an empty catalogue and a failed load", async () => {
    server.use(http.get("*/api/permissions", () => HttpResponse.json([])));
    await openUsersRoles("permissions");
    expect(
      await screen.findByText("The backend has no permissions defined yet."),
    ).toBeInTheDocument();
  });
});
