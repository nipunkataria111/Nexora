import { within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";

/**
 * Picks an option of a lookup dropdown (`SearchableSelect`): opens it and clicks the option whose
 * value or label is `choice`, as a person would.
 */
export async function chooseOption(user: UserEvent, combobox: HTMLElement, choice: string) {
  await user.click(combobox);
  const listboxId = combobox.getAttribute("aria-controls");
  const listbox = listboxId ? document.getElementById(listboxId) : null;
  if (!listbox) throw new Error("The dropdown didn't open.");
  const options = within(listbox).getAllByRole("option");
  const option =
    options.find((candidate) => candidate.dataset.value === choice) ??
    options.find((candidate) => candidate.firstElementChild?.textContent === choice);
  if (!option) throw new Error(`The dropdown has no option "${choice}".`);
  await user.click(option);
}

/** The labels a lookup dropdown offers, read by opening it and closing it again. */
export async function readOptionLabels(user: UserEvent, combobox: HTMLElement): Promise<string[]> {
  await user.click(combobox);
  const listboxId = combobox.getAttribute("aria-controls");
  const listbox = listboxId ? document.getElementById(listboxId) : null;
  const labels = listbox
    ? within(listbox)
        .queryAllByRole("option")
        .map((option) => option.firstElementChild?.textContent ?? "")
    : [];
  await user.keyboard("{Escape}");
  return labels;
}
