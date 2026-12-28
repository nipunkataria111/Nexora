import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";
import { chooseOption } from "../../../test/chooseOption";
import { MOCK_PRIMARY_PROJECT_ID } from "../../../test/mocks/projectsMockData";
import { FIRST_RENDER_TIMEOUT_MS, renderApp } from "../../../test/renderApp";
import { server } from "../../../test/server";

const PROJECT = { id: MOCK_PRIMARY_PROJECT_ID, name: "Healthcare Claims" };
// What the backend discovers per model; "mystery" is a model whose capacity isn't reported.
const CAPACITY: Record<string, number | null> = {
  large: 131_072,
  small: 32_768,
  mystery: null,
};

beforeEach(() => {
  server.use(
    http.get("*/api/me", () =>
      HttpResponse.json({
        userId: "user-1",
        status: "approved",
        displayName: "Test Admin",
        systemRoles: ["system_admin"],
        memberships: [],
      }),
    ),
    http.get("*/api/projects", ({ request }) => {
      const isArchived = new URL(request.url).searchParams.get("status") === "archived";
      return HttpResponse.json({ items: isArchived ? [] : [PROJECT], page: {} });
    }),
    http.get("*/llm-options", () =>
      HttpResponse.json([
        {
          id: "connection-1",
          name: "Primary",
          provider: "openai_compatible",
          providerDisplayName: "OpenAI compatible",
          endpointHost: "llm.example.test",
          requiresContextBudget: false,
        },
      ]),
    ),
    http.get("*/llm-options/agent-defaults", () =>
      HttpResponse.json({
        maxOutputTokens: 16_000,
        maxTokens: 600_000,
        maxCost: 5,
        maxTurns: 20,
        maxToolCalls: 20,
        temperature: 0.2,
        topP: null,
      }),
    ),
    http.get("*/llm-options/connection-1/models", () =>
      HttpResponse.json(
        Object.entries(CAPACITY).map(([modelId, contextTokens]) => ({
          modelId,
          displayName: modelId,
          contextTokens,
        })),
      ),
    ),
    http.get("*/llm-options/connection-1/model-context", ({ request }) => {
      const modelId = new URL(request.url).searchParams.get("modelId") ?? "";
      return HttpResponse.json({
        contextTokens: CAPACITY[modelId],
        maxOutputTokens: modelId === "small" ? 8_192 : 16_000,
      });
    }),
  );
});

async function openEditor() {
  const app = renderApp("/agents/new");
  const provider = await screen.findByRole(
    "combobox",
    { name: /^Provider/ },
    { timeout: FIRST_RENDER_TIMEOUT_MS },
  );
  return { ...app, provider };
}

const limitsButton = () => screen.getByRole("button", { name: /Agent Limits/ });
const field = (name: RegExp) => screen.getByLabelText(name);
const modelBox = () => screen.getByRole("combobox", { name: /^Model name/ });

describe("Agent runtime configuration", () => {
  it("shows only provider and model until Agent Limits is opened, and no capabilities", async () => {
    const { user } = await openEditor();

    expect(limitsButton()).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText(/Configure token, cost and execution limits/)).toBeInTheDocument();
    expect(field(/^Maximum tokens per run/)).not.toBeVisible();
    expect(screen.queryByText(/capabilit/i)).not.toBeInTheDocument();

    await user.click(limitsButton());
    expect(limitsButton()).toHaveAttribute("aria-expanded", "true");
    await waitFor(() => expect(field(/^Maximum tokens per run/)).toHaveValue(600_000));
    expect(field(/^Maximum output tokens/)).toHaveValue(16_000);
    expect(field(/^Maximum cost per run/)).toHaveValue(5);
    expect(field(/^Maximum model turns/)).toHaveValue(20);
    expect(field(/^Maximum tool calls/)).toHaveValue(20);
    expect(field(/^Temperature/)).toHaveValue(0.2);
    expect(field(/^Top P/)).toHaveValue(null);

    await user.clear(field(/^Maximum model turns/));
    await user.type(field(/^Maximum model turns/), "7");
    await user.click(limitsButton());
    await user.click(limitsButton());
    expect(field(/^Maximum model turns/)).toHaveValue(7);
  });

  it("sets the budget to the chosen model's capacity and follows a model change", async () => {
    const { user, provider } = await openEditor();
    await chooseOption(user, provider, "connection-1");
    await waitFor(() => expect(modelBox()).toBeEnabled());
    await user.click(limitsButton());
    const budget = () => field(/^Context window budget/);

    await chooseOption(user, modelBox(), "large");
    await waitFor(() => expect(budget()).toHaveValue(131_072));

    // A lower budget is the user's; more than the capacity is refused.
    await user.clear(budget());
    await user.type(budget(), "64000");
    expect(budget()).toHaveValue(64_000);
    await user.clear(budget());
    await user.type(budget(), "200000");
    expect(screen.getByText(/context capacity is 131,072 tokens/)).toBeInTheDocument();

    await chooseOption(user, modelBox(), "small");
    await waitFor(() => expect(budget()).toHaveValue(32_768));
    expect(field(/^Maximum output tokens/)).toHaveValue(8_192);
  });

  it("says when the capacity is unavailable and fills in no budget", async () => {
    const { user, provider } = await openEditor();
    await chooseOption(user, provider, "connection-1");
    await waitFor(() => expect(modelBox()).toBeEnabled());

    await chooseOption(user, modelBox(), "mystery");

    expect(await screen.findByText(/Context window capacity unavailable/)).toBeInTheDocument();
    await user.click(limitsButton());
    expect(field(/^Context window budget/)).toHaveValue(null);
  });
});
