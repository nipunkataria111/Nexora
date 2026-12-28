import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SNAPSHOT } from "../../test/authzSnapshot";
import {
  administratorPersona,
  personaOfRoles,
  setMockPersona,
  type MockPersona,
} from "../../test/mocks/authzMocks";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../test/renderApp";

/**
 * Every Workflows control, for every project role the backend has: enabled exactly when the backend's answer for that control's action is
 * "allowed". The roles and their decisions come from the exported snapshot; no role or permission is named here.
 */
const projectRoles = SNAPSHOT.roles.filter((role) => role.scope === "project");

const personas: [string, () => MockPersona][] = [
  ["the platform administrator", administratorPersona],
  ...projectRoles.map((role): [string, () => MockPersona] => [
    `project role ${role.name}`,
    () => personaOfRoles([role.name]),
  ]),
];

/** The screens are configuration: they open for whoever may change workflows, not for those who only read and run them. */
function mayOpen(persona: MockPersona) {
  return ["workflow.create", "workflow.update", "workflow.delete", "workflow.publish"].some(
    (action) => persona.project[action] === true,
  );
}

function expectEnabled(element: HTMLElement, allowed: boolean) {
  if (allowed) expect(element).toBeEnabled();
  else expect(element).toBeDisabled();
}

async function openWorkflows(persona: MockPersona) {
  setMockPersona(persona);
  const app = renderApp("/workflows");
  const table = await screen.findByRole(
    "table",
    { name: "Workflows" },
    { timeout: FIRST_RENDER_TIMEOUT_MS },
  );
  await waitFor(() =>
    expect(within(table).getAllByRole("button", { name: /^Delete / }).length).toBeGreaterThan(0),
  );
  return { ...app, table };
}

describe.each(personas)("the Workflows screen for %s", (_label, makePersona) => {
  it("offers exactly what the backend allows", async () => {
    const persona = makePersona();
    const allowed = (action: string) => persona.project[action] === true;

    if (!mayOpen(persona)) {
      setMockPersona(persona);
      renderApp("/workflows");
      expect(
        await screen.findByText(
          "You don't have access to this page",
          {},
          { timeout: FIRST_RENDER_TIMEOUT_MS },
        ),
      ).toBeInTheDocument();
      return;
    }

    const { table } = await openWorkflows(persona);
    await waitFor(() =>
      expectEnabled(
        screen.getByRole("button", { name: "Create workflow" }),
        allowed("workflow.create"),
      ),
    );
    for (const button of within(table).getAllByRole("button", { name: /^Duplicate / }))
      expectEnabled(button, allowed("workflow.create"));
    for (const button of within(table).getAllByRole("button", { name: /^(Activate|Deactivate) / }))
      expectEnabled(button, allowed("workflow.publish"));
    for (const button of within(table).getAllByRole("button", { name: /^Delete / }))
      expectEnabled(button, allowed("workflow.delete"));
  });

  it("lets a workflow be edited only when the backend allows updating it", async () => {
    const persona = makePersona();
    if (!mayOpen(persona)) return; // the screen itself is closed to them (checked above)

    const { table, user } = await openWorkflows(persona);
    await user.click(within(table).getAllByRole("link", { name: /^Open / })[0]);

    await user.click(
      await screen.findByRole("tab", { name: /Details/ }, { timeout: FIRST_RENDER_TIMEOUT_MS }),
    );
    const edit = await screen.findByRole(
      "button",
      { name: "Edit" },
      { timeout: FIRST_RENDER_TIMEOUT_MS },
    );
    await waitFor(() => expectEnabled(edit, persona.project["workflow.update"] === true));
  });
});
