import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { Provider } from "react-redux";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { createAppStore } from "../../../store/store";
import { server } from "../../../test/server";
import type { SystemLimits } from "../types";
import { SystemLimitsView } from "./SystemLimitsView";

// Arbitrary numbers made up for these tests: the product ships none.
const LIMITS: SystemLimits = {
  maxOutputTokens: 300,
  maxRunTokens: 9_000,
  maxRunCost: 4.5,
  maxTurns: 8,
  maxToolCalls: 9,
  maxConcurrentRuns: 3,
  maxTemperature: 1.25,
  maxOrchestrationRounds: 8,
  maxLoopIterations: 3,
};

/** The backend: it answers a read with `limits`, and keeps every body that a save sends. */
function serveBackend(limits: SystemLimits, saveReply?: Record<string, unknown>) {
  const savedBodies: unknown[] = [];
  server.use(
    http.get("*/system-limits", () => HttpResponse.json(limits)),
    http.put("*/system-limits", async ({ request }) => {
      savedBodies.push(await request.json());
      return saveReply
        ? HttpResponse.json(saveReply)
        : HttpResponse.json(
            { detail: "this operation requires a system administrator" },
            { status: 403 },
          );
    }),
  );
  return savedBodies;
}

function renderView() {
  const store = createAppStore();
  const user = userEvent.setup();
  render(
    <Provider store={store}>
      <MemoryRouter>
        <SystemLimitsView
          breadcrumbTrail={["Global Application", "Administration", "Run Limits"]}
        />
      </MemoryRouter>
    </Provider>,
  );
  return { store, user };
}

describe("SystemLimitsView", () => {
  it("shows the limits the administrator saved, and nothing preset", async () => {
    serveBackend(LIMITS);
    renderView();
    expect(await screen.findByLabelText("Maximum output tokens")).toHaveValue(300);
    expect(screen.getByLabelText("Maximum cost per run")).toHaveValue(4.5);
    expect(screen.queryByText(/Not set yet/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save limits" })).toBeDisabled();
  });

  it("says runs are refused while a limit is not set, and leaves its field blank", async () => {
    serveBackend({ ...LIMITS, maxTurns: null, maxTemperature: null });
    renderView();
    expect(await screen.findByLabelText("Maximum model turns per run")).toHaveValue(null);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Not set yet: maximum model turns per run, maximum temperature. Runs are refused until every limit has a value.",
    );
  });

  it("says an unset workflow ceiling only stops publishing the workflows that use it", async () => {
    serveBackend({ ...LIMITS, maxOrchestrationRounds: null, maxLoopIterations: null });
    renderView();
    expect(await screen.findByLabelText("Maximum loop iterations")).toHaveValue(null);
    const notes = screen.getAllByRole("status").map((note) => note.textContent);
    expect(notes).toEqual([
      "Not set yet: maximum orchestration rounds, maximum loop iterations. Workflows that use them can't be published until they have a value.",
    ]);
  });

  it("saves what was typed and warns about agents now above a limit", async () => {
    const savedBodies = serveBackend(LIMITS, {
      ...LIMITS,
      maxOutputTokens: 450,
      warnings: [{ limit: "maxRunCost", kind: "agents", count: 2 }],
    });
    const { user } = renderView();
    const output = await screen.findByLabelText("Maximum output tokens");
    await user.clear(output);
    await user.type(output, "450");
    await user.click(screen.getByRole("button", { name: "Save limits" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "2 agents have a value above the new maximum cost per run.",
    );
    expect(savedBodies).toEqual([{ ...LIMITS, maxOutputTokens: 450 }]);
    expect(screen.getByLabelText("Maximum output tokens")).toHaveValue(450);
    expect(screen.getByRole("button", { name: "Save limits" })).toBeDisabled();
  });

  it("refuses a bad value on its field without calling the backend", async () => {
    const savedBodies = serveBackend(LIMITS, { ...LIMITS, warnings: [] });
    const { user } = renderView();
    const turns = await screen.findByLabelText("Maximum model turns per run");
    await user.clear(turns);
    await user.type(turns, "2.5");
    await user.click(screen.getByRole("button", { name: "Save limits" }));

    expect(
      await screen.findByText("Enter a positive whole number, or leave it blank."),
    ).toBeVisible();
    expect(savedBodies).toEqual([]);
  });

  it("keeps the typed values when the backend refuses the save", async () => {
    const savedBodies = serveBackend(LIMITS);
    const { user } = renderView();
    const output = await screen.findByLabelText("Maximum output tokens");
    await user.clear(output);
    await user.type(output, "500");
    await user.click(screen.getByRole("button", { name: "Save limits" }));

    await waitFor(() => expect(savedBodies).toHaveLength(1));
    expect(screen.getByLabelText("Maximum output tokens")).toHaveValue(500);
    await waitFor(() => expect(screen.getByRole("button", { name: "Save limits" })).toBeEnabled());
  });

  it("offers a retry when the limits cannot be loaded", async () => {
    let isBackendDown = true; // the client retries a failed read, so the backend stays down until the error shows
    server.use(
      http.get("*/system-limits", () =>
        isBackendDown
          ? HttpResponse.json({ detail: "down" }, { status: 500 })
          : HttpResponse.json(LIMITS),
      ),
    );
    const { user } = renderView();
    const retry = await screen.findByRole("button", { name: "Try again" });
    isBackendDown = false;
    await user.click(retry);
    expect(await screen.findByLabelText("Maximum output tokens")).toHaveValue(300);
  });
});
