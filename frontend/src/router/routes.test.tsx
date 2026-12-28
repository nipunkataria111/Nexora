import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { NAVIGATION_ITEMS } from "../layouts/AppShell/navigation";
import { renderApp } from "../test/renderApp";
import { server } from "../test/server";

describe("app routing", () => {
  it("redirects unauthenticated users to sign-in without rendering protected content", async () => {
    server.use(
      http.get("*/api/me", () => HttpResponse.json({}, { status: 401 })),
      http.get("*/api/llm-configurations", () => {
        throw new Error("Protected data must not be requested without a session");
      }),
    );
    const { router } = renderApp("/llm-configuration");

    expect(await screen.findByRole("heading", { name: "Sign in to NEXORA" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/sign-in");
    expect(screen.getByRole("button", { name: "Sign in with Microsoft" })).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Main" })).not.toBeInTheDocument();
  });

  it("offers a retry, not the sign-in page, when the session can't be checked", async () => {
    server.use(http.get("*/api/me", () => HttpResponse.json({ title: "down" }, { status: 503 })));
    const { user, router } = renderApp("/agents");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong on our side. Please try again.");
    expect(router.state.location.pathname).toBe("/agents");

    server.resetHandlers();
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Agents" })).toBeInTheDocument();
  });

  it("redirects the root path to LLM Configuration", async () => {
    const { router } = renderApp("/");
    expect(await screen.findByRole("heading", { name: "LLM Configuration" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/llm-configuration");
  });

  it("renders the full sidebar and marks unbuilt screens as under development", async () => {
    const { user } = renderApp("/llm-configuration");
    const navigation = await screen.findByRole("navigation", { name: "Main" });

    // the signed-in mock user may open everything: every destination the app lists in the sidebar
    const expectedLabels = NAVIGATION_ITEMS.filter((item) => !item.hiddenFromSidebar).map(
      (item) => item.label,
    );
    // project destinations appear once the backend has answered for the active project
    await waitFor(() =>
      expect(
        within(navigation)
          .getAllByRole("link")
          .map((link) => link.textContent),
      ).toEqual(expectedLabels),
    );
    expect(within(navigation).getByRole("link", { name: "LLM Configuration" })).toHaveAttribute(
      "aria-current",
      "page",
    );

    await user.click(within(navigation).getByRole("link", { name: "General Settings" }));
    expect(await screen.findByText("Under development ⚙️")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "General Settings" })).toBeInTheDocument();
    expect(within(navigation).getByRole("link", { name: "General Settings" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("shows the signed-in user in the sidebar", async () => {
    renderApp("/llm-configuration");
    expect(await screen.findByText("Michael Lee")).toBeInTheDocument();
    expect(screen.getByText("Administrator")).toBeInTheDocument();
  });
});
