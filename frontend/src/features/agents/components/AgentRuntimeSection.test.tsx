import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { SystemLimits } from "../../systemLimits";
import type { AgentFormValues } from "../types";
import { AgentRuntimeSection } from "./AgentRuntimeSection";

// Arbitrary numbers made up for these tests: the product ships none.
const SYSTEM_LIMITS: SystemLimits = {
  maxOutputTokens: 4_000,
  maxRunTokens: 50_000,
  maxRunCost: 3.5,
  maxTurns: 12,
  maxToolCalls: 15,
  maxConcurrentRuns: 2,
  maxTemperature: 1.2,
  maxOrchestrationRounds: 8,
  maxLoopIterations: 3,
};

const EMPTY_FORM: AgentFormValues = {
  name: "",
  description: "",
  llmConfigurationId: "",
  modelName: "",
  skillId: "",
  instructions: "",
  maxTokens: "",
  maxRunTokens: "",
  maxRunCost: "",
  maxTurns: "",
  maxToolCalls: "",
  contextTokens: "",
  temperature: "",
  topP: "",
  toolIds: [],
};

function renderSection(systemLimits: SystemLimits | null, onChange = vi.fn()) {
  render(
    <AgentRuntimeSection
      formValues={EMPTY_FORM}
      fieldErrors={{}}
      modelContext={{ status: "idle" }}
      requiresContextBudget={false}
      systemLimits={systemLimits}
      onChange={onChange}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: /Agent Limits/ }));
  return onChange;
}

describe("AgentRuntimeSection limits", () => {
  it("starts every limit blank and names what the administrator allows", () => {
    renderSection(SYSTEM_LIMITS);
    [
      "Maximum output tokens",
      "Maximum tokens per run",
      "Maximum cost per run",
      "Temperature",
    ].forEach((label) => expect(screen.getByLabelText(label)).toHaveValue(null));
    expect(screen.getByLabelText("Maximum output tokens")).toHaveAttribute(
      "placeholder",
      "Up to 4000",
    );
    expect(screen.getByLabelText("Maximum cost per run")).toHaveAttribute(
      "placeholder",
      "Up to 3.5",
    );
    expect(screen.getByLabelText("Maximum model turns per run")).toHaveAttribute(
      "placeholder",
      "Up to 12",
    );
    expect(screen.getByText(/System limit: 50,000\./)).toBeInTheDocument();
    expect(screen.getByText(/System limit: 15\./)).toBeInTheDocument();
  });

  it("says so when the administrator has not set a limit yet", () => {
    renderSection({ ...SYSTEM_LIMITS, maxTurns: null });
    expect(
      screen.getByText(
        /No system limit is set yet: runs are refused until an administrator sets one\./,
      ),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Maximum model turns per run")).toHaveAttribute("placeholder", "");
  });

  it("shows no system limit, and no number of its own, while the limits are unknown", () => {
    renderSection(null);
    expect(screen.queryByText(/System limit/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Maximum tokens per run")).toHaveAttribute("placeholder", "");
    expect(screen.getByLabelText("Temperature")).toHaveAttribute("placeholder", "");
  });

  it("hands each typed limit to the form under its own field", async () => {
    const onChange = renderSection(SYSTEM_LIMITS);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Maximum model turns per run"), "7");
    await user.type(screen.getByLabelText("Maximum tool calls per run"), "9");
    await user.type(screen.getByLabelText("Maximum tokens per run"), "2");
    expect(onChange.mock.calls).toEqual([
      ["maxTurns", "7"],
      ["maxToolCalls", "9"],
      ["maxRunTokens", "2"],
    ]);
  });
});
