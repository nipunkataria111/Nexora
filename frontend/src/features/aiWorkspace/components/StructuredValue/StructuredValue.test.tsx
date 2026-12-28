import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { StructuredValue } from "./StructuredValue";

const SEARCH_RESULT = JSON.stringify({
  query: "India Medical Devices Rules 2017 classification",
  follow_up_questions: null,
  answer: null,
  images: [],
  results: [
    {
      url: "https://example.com/cdsco-registration",
      title: "CDSCO Medical Devices Registration in 2026",
      content: "| Device class | Licensing authority |\n| --- | --- |\n| Class A | State |",
      score: 0.91,
    },
  ],
});

describe("StructuredValue", () => {
  it("shows a tool's JSON result as labelled fields, linked results and formatted tables", () => {
    render(<StructuredValue text={SEARCH_RESULT} label="web_search result" />);

    expect(screen.getByText("Query")).toBeVisible();
    expect(screen.getByText("India Medical Devices Rules 2017 classification")).toBeVisible();
    // Empty values (null answer, no images) are left out.
    expect(screen.queryByText("Answer")).not.toBeInTheDocument();
    expect(screen.queryByText("Images")).not.toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "CDSCO Medical Devices Registration in 2026" }),
    ).toHaveAttribute("href", "https://example.com/cdsco-registration");
    const table = screen.getByRole("table");
    expect(within(table).getByRole("columnheader", { name: "Device class" })).toBeVisible();
    expect(screen.getByText("0.91")).toBeVisible();
  });

  it("shows the raw JSON on request", async () => {
    const user = userEvent.setup();
    const { container } = render(
      <StructuredValue text='{"query":"gloves","max_results":5}' label="web_search arguments" />,
    );

    await user.click(screen.getByRole("button", { name: "Show web_search arguments raw" }));

    expect(container.querySelector("pre")?.textContent).toBe(
      '{\n  "query": "gloves",\n  "max_results": 5\n}',
    );
  });

  it("keeps plain text as written", () => {
    render(<StructuredValue text="2 passages found" label="rag_search result" />);

    expect(screen.getByText("2 passages found")).toBeVisible();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
