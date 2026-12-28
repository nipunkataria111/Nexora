import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../../test/renderApp";
import { FIGMA_SCENARIO_NAMES, FIGMA_SCENARIOS } from "./figmaReferenceScenarios";

// The Figma reference scenarios exist for visual development. These tests keep them honest: every
// frame renders in the real screen component, says it is simulated, and cannot reach the platform.

async function renderScenario(name: string) {
  const rendered = renderApp(`/ai-workspace?fixture=${name}`);
  await screen.findByRole("note", {}, { timeout: FIRST_RENDER_TIMEOUT_MS });
  return rendered;
}

describe.each(FIGMA_SCENARIO_NAMES)("scenario %s", (scenarioName) => {
  const scenario = FIGMA_SCENARIOS[scenarioName];

  it("renders its Figma frame's run card, labelled as simulated", async () => {
    await renderScenario(scenarioName);

    expect(screen.getByRole("note")).toHaveTextContent(
      `Simulated development scenario · Figma ${scenario.frameId}`,
    );
    // The run is a card in the conversation (its details open or closed by the run's state).
    const card = screen.getByRole("region", { name: "PRD Analysis execution" });
    expect(within(card).getByRole("button", { name: /steps/ })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "PRD Analysis progress" })).not.toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: "Agent Workflow" })).not.toBeInTheDocument();
    expect(
      screen.getByText("Simulated run. Not connected to an orchestration engine."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Restart demo" })).toBeInTheDocument();
  });

  it(`${scenario.hasGlobalSearch ? "shows" : "hides"} the top bar search`, async () => {
    await renderScenario(scenarioName);

    expect(screen.queryByRole("search") !== null).toBe(scenario.hasGlobalSearch);
  });
});

describe("the awaiting-input frames", () => {
  it("show the question, the missing-information note, a drafted answer and the reply box", async () => {
    await renderScenario("awaiting-input");

    const question = screen.getByRole("article", { name: "Business Rules Agent" });
    expect(within(question).getByText("Needs Input")).toBeInTheDocument();
    expect(
      within(question).getByText("How should the system handle duplicate claim submissions?"),
    ).toBeInTheDocument();
    expect(within(question).getByText(/^Missing from the PRD:/)).toBeInTheDocument();
    expect(within(question).getByRole("textbox", { name: /Your response/ })).toHaveValue(
      "Flag duplicate claim submissions and send them for manual review before further processing.",
    );
    expect(screen.getByText("Replying to")).toBeInTheDocument();
    expect(screen.getByText("Prototype controls (simulated)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel execution" })).toBeInTheDocument();
  });

  it("never deliver the answer to anything", async () => {
    const { user } = await renderScenario("awaiting-input");
    const question = screen.getByRole("article", { name: "Business Rules Agent" });

    await user.click(within(question).getByRole("button", { name: "Submit information" }));

    expect(
      await within(question).findByText(
        /Simulated development scenario: the answer was not delivered/,
      ),
    ).toBeInTheDocument();
  });
});

describe("the running frame", () => {
  it("shows the working agent, its elapsed time and the earlier confirmation exchange", async () => {
    await renderScenario("running");

    expect(
      within(screen.getByRole("log", { name: "Conversation" })).getByText(
        "Business Rules Agent is working...",
      ),
    ).toBeInTheDocument();
    const card = screen.getByRole("region", { name: "PRD Analysis execution" });
    expect(within(card).getByText("1m 7s")).toBeInTheDocument();
    expect(screen.getByText("Here is how I understood your instruction:")).toBeInTheDocument();
    expect(screen.getByText("Confirmed as version 1.")).toBeInTheDocument();
    expect(screen.getByText("Answered and confirmed (version 1).")).toBeInTheDocument();
    expect(screen.queryByText("Replying to")).not.toBeInTheDocument();
  });
});

describe("the completed frame", () => {
  it("shows the requirements table with its actions, and no way to cancel", async () => {
    await renderScenario("completed");

    const result = screen.getByRole("region", { name: "Requirements summary" });
    expect(within(result).getByText("5 requirements · 2 gaps flagged")).toBeInTheDocument();
    expect(within(result).getAllByRole("button", { name: /^Edit REQ-/ })).toHaveLength(5);
    expect(screen.getByRole("button", { name: "Download CSV" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "View in History" })).toBeInTheDocument();
    expect(
      screen.getByText("PRD Analysis is complete. All 6 agents finished."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel execution" })).not.toBeInTheDocument();
    expect(screen.queryByText("Prototype controls (simulated)")).not.toBeInTheDocument();
  });
});

describe("outside the scenarios", () => {
  it("the workspace carries no simulated label and no fixture content", async () => {
    renderApp("/ai-workspace");
    await screen.findByRole("heading", { name: "AI Workspace", level: 1 });

    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    expect(screen.queryByText("Prototype controls (simulated)")).not.toBeInTheDocument();
    expect(screen.queryByText("Restart demo")).not.toBeInTheDocument();
  });
});
