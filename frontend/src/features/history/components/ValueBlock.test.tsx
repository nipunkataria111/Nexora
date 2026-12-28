import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ValueBlock } from "./ValueBlock";

describe("ValueBlock", () => {
  it("shows an agent's Markdown formatted: headings, lists and emphasis", () => {
    render(
      <ValueBlock
        value={
          "## Competitors\n\nWhat we can say:\n- India has a large **textile** base\n- Tiruppur"
        }
        isFull
      />,
    );

    expect(screen.getByRole("heading", { name: "Competitors" })).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByText("textile").tagName).toBe("STRONG");
    expect(screen.queryByText(/##/)).not.toBeInTheDocument();
  });

  it("keeps JSON as pretty-printed code", () => {
    const { container } = render(<ValueBlock value='{"segment":"D2C","size":1000}' />);

    expect(container.querySelector("pre")?.textContent).toBe(
      '{\n  "segment": "D2C",\n  "size": 1000\n}',
    );
  });

  it("clips a long value until Show more", () => {
    render(
      <ValueBlock value={Array.from({ length: 20 }, (_, line) => `Line ${line}`).join("\n")} />,
    );

    expect(screen.getByRole("button", { name: "Show more" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });
});
