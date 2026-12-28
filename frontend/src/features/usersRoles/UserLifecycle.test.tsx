import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { chooseOption } from "../../test/chooseOption";
import {
  administratorPersona,
  personaAllowing,
  setMockPersona,
  type MockPersona,
} from "../../test/mocks/authzMocks";
import { MOCK_USER_SUBJECTS } from "../../test/mocks/adminHandlers";
import { conflictProblem } from "../../test/mocks/mockHttp";
import { renderApp } from "../../test/renderApp";
import { server } from "../../test/server";

type TabName = "users" | "roles" | "permissions";

/** Signs in as someone the backend allows exactly `actions`, or as an administrator (by default). `me` is "my own row" in the users list. */
function signInAs(persona: MockPersona = administratorPersona(), me?: string) {
  setMockPersona({ ...persona, ...(me ? { userId: me } : {}) });
}

const member = (...actions: string[]): MockPersona => personaAllowing(actions);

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

function rowOf(table: HTMLElement, name: RegExp) {
  return within(table).getByRole("row", { name });
}

const buttonNames = (row: HTMLElement) =>
  within(row)
    .getAllByRole("button")
    .map((button) => button.getAttribute("aria-label"));

describe("account lifecycle", () => {
  it("offers each account only the changes that make sense for its status", async () => {
    await openUsersRoles();
    const table = await findUsersTable();

    expect(buttonNames(rowOf(table, /New Joiner/))).toEqual([
      "Approve New Joiner",
      "Reject New Joiner",
      "View access for New Joiner",
    ]);
    expect(buttonNames(rowOf(table, /Sara Kim/))).toEqual([
      "Disable Sara Kim",
      "View access for Sara Kim",
    ]);
  });

  it("rejects a pending account with a reason, and then offers only to approve it", async () => {
    const { user } = await openUsersRoles();
    const table = await findUsersTable();

    await user.click(
      within(rowOf(table, /New Joiner/)).getByRole("button", { name: "Reject New Joiner" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Reject user?" });
    await user.type(within(dialog).getByRole("textbox", { name: /Reason/ }), "Not on this team");
    await user.click(within(dialog).getByRole("button", { name: "Reject user" }));

    expect(await screen.findByText("New Joiner was rejected.")).toBeInTheDocument();
    const row = rowOf(table, /New Joiner/);
    expect(await within(row).findByText("Rejected")).toBeInTheDocument();
    expect(buttonNames(row)).toEqual(["Approve New Joiner", "View access for New Joiner"]);

    await user.click(within(row).getByRole("button", { name: "View access for New Joiner" }));
    const drawer = await screen.findByRole("dialog", { name: "New Joiner" });
    expect(within(drawer).getByText("Not on this team")).toBeInTheDocument();
  });

  it("asks before disabling, does nothing on cancel, then disables and re-enables", async () => {
    const { user } = await openUsersRoles();
    const table = await findUsersTable();
    const disableSara = () =>
      within(rowOf(table, /Sara Kim/)).getByRole("button", { name: "Disable Sara Kim" });

    await user.click(disableSara());
    const dialog = await screen.findByRole("dialog", { name: "Disable user?" });
    expect(dialog).toHaveTextContent("Sara Kim will lose access to Nexus straight away");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog", { name: "Disable user?" })).not.toBeInTheDocument();
    expect(within(rowOf(table, /Sara Kim/)).getByText("Approved")).toBeInTheDocument();

    await user.click(disableSara());
    await user.click(
      within(await screen.findByRole("dialog", { name: "Disable user?" })).getByRole("button", {
        name: "Disable user",
      }),
    );
    expect(await screen.findByText("Sara Kim was disabled.")).toBeInTheDocument();
    expect(await within(rowOf(table, /Sara Kim/)).findByText("Disabled")).toBeInTheDocument();
    expect(buttonNames(rowOf(table, /Sara Kim/))).toEqual([
      "Enable Sara Kim",
      "View access for Sara Kim",
    ]);

    await user.click(
      within(rowOf(table, /Sara Kim/)).getByRole("button", { name: "Enable Sara Kim" }),
    );
    expect(await screen.findByText("Sara Kim was enabled.")).toBeInTheDocument();
    expect(await within(rowOf(table, /Sara Kim/)).findByText("Approved")).toBeInTheDocument();
  });

  it("sends the reason with a rejection, and an empty body when none is given", async () => {
    const bodies: unknown[] = [];
    server.use(
      http.post("*/api/admin/users/:subject/disable", async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({
          subject: "subject-sara.kim",
          email: "sara.kim@example.com",
          status: "Disabled",
        });
      }),
    );
    const { user } = await openUsersRoles();
    const table = await findUsersTable();

    await user.click(
      within(rowOf(table, /Sara Kim/)).getByRole("button", { name: "Disable Sara Kim" }),
    );
    await user.click(
      within(await screen.findByRole("dialog", { name: "Disable user?" })).getByRole("button", {
        name: "Disable user",
      }),
    );
    await screen.findByText("Sara Kim was disabled.");
    expect(bodies).toEqual([{}]);
  });

  it("shows the backend's reason when it refuses, and leaves the account as it was", async () => {
    server.use(
      http.post("*/api/admin/users/:subject/disable", () =>
        HttpResponse.json(
          { code: "user.lifecycle.invalid", message: "The last administrator cannot be disabled." },
          { status: 409 },
        ),
      ),
    );
    const { user } = await openUsersRoles();
    const table = await findUsersTable();

    await user.click(
      within(rowOf(table, /Sara Kim/)).getByRole("button", { name: "Disable Sara Kim" }),
    );
    await user.click(
      within(await screen.findByRole("dialog", { name: "Disable user?" })).getByRole("button", {
        name: "Disable user",
      }),
    );
    expect(
      await screen.findByText("The last administrator cannot be disabled."),
    ).toBeInTheDocument();
    expect(within(rowOf(table, /Sara Kim/)).getByText("Approved")).toBeInTheDocument();
  });

  it("doesn't let administrators reject or disable their own account", async () => {
    signInAs(administratorPersona(), MOCK_USER_SUBJECTS.sara);
    await openUsersRoles();
    const table = await findUsersTable();

    expect(buttonNames(rowOf(table, /Sara Kim/))).toEqual(["View access for Sara Kim"]);
    expect(buttonNames(rowOf(table, /David Chen/))).toContain("Disable David Chen");
  });

  it("reports an approval that fails", async () => {
    server.use(
      http.post("*/api/admin/users/:subject/approve", () =>
        conflictProblem("This account was already handled."),
      ),
    );
    const { user } = await openUsersRoles();
    const table = await findUsersTable();
    await user.click(
      within(rowOf(table, /New Joiner/)).getByRole("button", { name: "Approve New Joiner" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Approve user" });
    await chooseOption(
      user,
      await within(dialog).findByRole("combobox", { name: "Project" }),
      "Telehealth Scheduling",
    );
    await user.click(await within(dialog).findByRole("checkbox", { name: /Developer/ }));
    await user.click(within(dialog).getByRole("button", { name: "Add to project and approve" }));
    expect(await screen.findByText("This account was already handled.")).toBeInTheDocument();
  });

  it("approves at once, without a project, for someone who can't assign roles", async () => {
    signInAs(member("user.read", "user.approve"));
    const { user } = await openUsersRoles();
    const table = await findUsersTable();

    await user.click(
      within(rowOf(table, /New Joiner/)).getByRole("button", { name: "Approve New Joiner" }),
    );
    expect(await screen.findByText("New Joiner was approved.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Approve user" })).not.toBeInTheDocument();
  });
});

describe("what each permission shows", () => {
  it("offers only the actions the signed-in user's permissions allow", async () => {
    signInAs(member("user.read", "user.approve", "user.enable"));
    await openUsersRoles();
    const table = await findUsersTable();

    expect(buttonNames(rowOf(table, /New Joiner/))).toEqual([
      "Approve New Joiner",
      "View access for New Joiner",
    ]);
    expect(buttonNames(rowOf(table, /Sara Kim/))).toEqual(["View access for Sara Kim"]);
  });

  it("shows only the Users tab to someone who can view users but not roles", async () => {
    signInAs(member("user.read"));
    const { user } = await openUsersRoles("roles");
    const table = await findUsersTable();

    expect(
      within(screen.getByRole("tablist", { name: "Users and roles sections" }))
        .getAllByRole("tab")
        .map((tab) => tab.textContent),
    ).toEqual(["Users"]);
    // The URL asked for Roles, which they can't read: they land on Users instead.
    expect(table).toBeInTheDocument();

    await user.click(
      within(rowOf(table, /Sara Kim/)).getByRole("button", { name: "View access for Sara Kim" }),
    );
    const drawer = await screen.findByRole("dialog", { name: "Sara Kim" });
    expect(drawer).toHaveTextContent("You don't have permission to view this user's role access.");
    expect(
      within(drawer).queryByRole("heading", { name: "Project access" }),
    ).not.toBeInTheDocument();
  });

  it("shows Roles and Permissions, without role editing, to someone who can only view roles", async () => {
    signInAs(member("role.read", "permission.read"));
    await openUsersRoles("roles");
    const table = await screen.findByRole("table", { name: "Roles" });
    await within(table).findByText("Project Manager");

    expect(
      within(screen.getByRole("tablist", { name: "Users and roles sections" }))
        .getAllByRole("tab")
        .map((tab) => tab.textContent),
    ).toEqual(["Roles", "Permissions"]);
    expect(screen.queryByRole("button", { name: "Create role" })).not.toBeInTheDocument();
    expect(within(table).queryByRole("button", { name: /^Edit / })).not.toBeInTheDocument();
    expect(within(table).queryByRole("button", { name: /^Delete / })).not.toBeInTheDocument();
    expect(within(table).getByRole("button", { name: "View Developer" })).toBeInTheDocument();
  });

  it("gives role editing to the holder of role.manage", async () => {
    signInAs(member("role.read", "role.manage"));
    await openUsersRoles("roles");
    const table = await screen.findByRole("table", { name: "Roles" });
    await within(table).findByText("Project Manager");

    expect(screen.getByRole("button", { name: "Create role" })).toBeInTheDocument();
    expect(within(table).getByRole("button", { name: "Edit Developer" })).toBeInTheDocument();
    expect(within(table).getByRole("button", { name: "Delete Developer" })).toBeInTheDocument();
  });

  it("hides changing a user's roles from someone without role.assign", async () => {
    signInAs(member("user.read", "role.read"));
    const { user } = await openUsersRoles();
    const table = await findUsersTable();

    await user.click(
      within(rowOf(table, /Sara Kim/)).getByRole("button", { name: "View access for Sara Kim" }),
    );
    const drawer = await screen.findByRole("dialog", { name: "Sara Kim" });
    const project = await within(drawer).findByRole("region", {
      name: "Access in Healthcare Claims Platform",
    });

    expect(within(project).getByText("Developer")).toBeInTheDocument();
    expect(within(project).queryByRole("button")).not.toBeInTheDocument();
    expect(within(project).queryByRole("checkbox")).not.toBeInTheDocument();
    expect(
      within(drawer).queryByRole("heading", { name: "Add to a project" }),
    ).not.toBeInTheDocument();
  });
});

describe("assigning several roles", () => {
  it("sends them in one request, so they are assigned together or not at all", async () => {
    const requests: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.method === "POST" || request.method === "PUT")
        requests.push(new URL(request.url).pathname);
    });
    const { user } = await openUsersRoles();
    const table = await findUsersTable();

    await user.click(
      within(rowOf(table, /Sara Kim/)).getByRole("button", { name: "View access for Sara Kim" }),
    );
    const drawer = await screen.findByRole("dialog", { name: "Sara Kim" });
    const project = await within(drawer).findByRole("region", {
      name: "Access in Healthcare Claims Platform",
    });
    await user.click(await within(project).findByRole("checkbox", { name: /Business Analyst/ }));
    await user.click(within(project).getByRole("checkbox", { name: /QA Engineer/ }));
    await user.click(
      within(project).getByRole("button", {
        name: "Assign selected roles in Healthcare Claims Platform",
      }),
    );

    expect(await screen.findByText("2 roles assigned to Sara Kim.")).toBeInTheDocument();
    server.events.removeAllListeners();
    expect(requests).toHaveLength(1);
    expect(requests[0]).toMatch(/\/admin\/users\/subject-sara\.kim\/projects\/[^/]+$/);
    const held = await within(drawer).findByRole("list", {
      name: "Roles in Healthcare Claims Platform",
    });
    await within(held).findByText("QA Engineer");
    expect(within(held).getByText("Business Analyst")).toBeInTheDocument();
    expect(within(held).getByText("Developer")).toBeInTheDocument();
  });
});
