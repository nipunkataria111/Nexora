import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { MultiSelect } from "./MultiSelect";

const OPTIONS = [
  { value: "r1", label: "Product Strategist" },
  { value: "r2", label: "Requirement Engineer" },
  { value: "r3", label: "project_viewer" },
];

function Harness({ onDocumentKey }: { onDocumentKey?: (key: string) => void }) {
  const [values, setValues] = useState<string[]>([]);
  return (
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions
    <div onKeyDown={(event) => onDocumentKey?.(event.key)}>
      <MultiSelect
        aria-label="Roles"
        options={OPTIONS}
        values={values}
        onValuesChange={setValues}
      />
      <p>chosen: {values.join(",")}</p>
    </div>
  );
}

describe("MultiSelect", () => {
  it("ticks several options while the list stays open, and unticks them", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const field = screen.getByRole("combobox", { name: "Roles" });

    await user.click(field);
    await user.click(screen.getByRole("option", { name: "Product Strategist" }));
    await user.click(screen.getByRole("option", { name: "Requirement Engineer" }));
    expect(screen.getByText("chosen: r1,r2")).toBeVisible();
    expect(screen.getByRole("listbox")).toBeVisible();

    await user.click(screen.getByRole("option", { name: "Product Strategist" }));
    expect(screen.getByText("chosen: r2")).toBeVisible();
  });

  it("filters by typing and reads the chosen names once closed", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const field = screen.getByRole("combobox", { name: "Roles" });

    await user.click(field);
    await user.click(screen.getByRole("option", { name: "project_viewer" }));
    await user.type(field, "requirement", { skipClick: true });
    expect(screen.getAllByRole("option")).toHaveLength(1);
    await user.keyboard("{Enter}{Tab}");
    expect(field).toHaveValue("Requirement Engineer, project_viewer");
  });

  it("closes only its list on Escape, so a dialog around it stays open", async () => {
    const user = userEvent.setup();
    const onDocumentKey = vi.fn();
    render(<Harness onDocumentKey={onDocumentKey} />);

    await user.click(screen.getByRole("combobox", { name: "Roles" }));
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(onDocumentKey).not.toHaveBeenCalledWith("Escape");
  });
});
