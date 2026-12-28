import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { chooseOption } from "../../test/chooseOption";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";
import { server } from "../../test/server";

const PHASES_URL = "*/projects/:projectId/phases";

const PHASE = {
  id: "phase-1",
  name: "Discovery",
  position: 1,
  status: "not_started",
  rowVersion: 3,
  roles: [{ id: "role-1", name: "Builder" }],
  roleRestricted: true,
  workflows: [],
};

async function openCreateDialog() {
  const rendered = renderApp("/workflows");
  await rendered.user.click(
    await screen.findByRole(
      "button",
      { name: "Create workflow" },
      { timeout: FIRST_RENDER_TIMEOUT_MS },
    ),
  );
  return { ...rendered, dialog: await screen.findByRole("dialog", { name: "Create workflow" }) };
}

describe("Create workflow in a project phase", () => {
  it("creates the workflow inside the chosen phase, with no roles of its own", async () => {
    let created: Record<string, unknown> | null = null;
    server.use(
      http.get(PHASES_URL, () => HttpResponse.json({ editable: false, phases: [PHASE] })),
      http.post("*/projects/:projectId/workflows", async ({ request }) => {
        created = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(
          { id: "wf-new", name: "New flow", status: "draft" },
          { status: 201 },
        );
      }),
    );
    const { user, dialog } = await openCreateDialog();
    const typeSelect = await within(dialog).findByRole("combobox", { name: /Workflow type/ });
    await waitFor(() => expect(typeSelect).not.toHaveValue(""));
    await user.type(within(dialog).getByLabelText(/Name/), "New flow");
    await user.type(within(dialog).getByLabelText(/^Description/), "Does a thing.");
    expect(within(dialog).queryByLabelText(/Assigned roles/)).not.toBeInTheDocument();
    await chooseOption(user, await within(dialog).findByLabelText(/^Phase/), "Discovery");
    expect(within(dialog).getByText(/Seen by: Builder/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Create and open builder" }));

    await waitFor(() => expect(created).toMatchObject({ name: "New flow", phaseId: "phase-1" }));
    expect(created).not.toHaveProperty("assignedRoleIds");
  });

  it("will not create a workflow without a phase", async () => {
    let posted = false;
    server.use(
      http.get(PHASES_URL, () => HttpResponse.json({ editable: true, phases: [PHASE] })),
      http.post("*/projects/:projectId/workflows", () => {
        posted = true;
        return HttpResponse.json({}, { status: 201 });
      }),
    );
    const { user, dialog } = await openCreateDialog();
    const typeSelect = await within(dialog).findByRole("combobox", { name: /Workflow type/ });
    await waitFor(() => expect(typeSelect).not.toHaveValue(""));
    await user.type(within(dialog).getByLabelText(/Name/), "New flow");
    await user.type(within(dialog).getByLabelText(/^Description/), "Does a thing.");
    await user.click(within(dialog).getByRole("button", { name: "Create and open builder" }));

    expect(
      await within(dialog).findByText("Choose the phase this workflow belongs to."),
    ).toBeInTheDocument();
    expect(posted).toBe(false);
  });
});
