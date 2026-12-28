import { screen } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { FIRST_RENDER_TIMEOUT_MS } from "./renderApp";

/** Picks a workflow (or "Auto") in the AI Workspace's selector, as a person would. */
export async function chooseWorkflow(user: UserEvent, workflowName: string): Promise<void> {
  await user.click(
    await screen.findByRole("combobox", { name: "Workflow" }, { timeout: FIRST_RENDER_TIMEOUT_MS }),
  );
  // An option's name is its label followed by its description.
  await user.click(
    await screen.findByRole("option", { name: (name) => name.startsWith(workflowName) }),
  );
}
