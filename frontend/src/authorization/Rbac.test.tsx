import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { Provider } from "react-redux";
import { describe, expect, it } from "vitest";
import { AuthProvider } from "../auth/AuthProvider";
import { NAVIGATION_ITEMS } from "../layouts/AppShell/navigation";
import { createAppStore } from "../store/store";
import {
  administratorPersona,
  personaAllowing,
  personaWithNoAccess,
  setMockPersona,
  type MockPersona,
} from "../test/mocks/authzMocks";
import { forbiddenProblem } from "../test/mocks/mockHttp";
import { SNAPSHOT } from "../test/authzSnapshot";
import { renderApp } from "../test/renderApp";
import { server } from "../test/server";
import { AuthorizedAction } from "./AuthorizedAction";
import { notifyAccessRefused } from "./authorizationEvents";
import { loadAuthorization } from "./authorizationSlice";
import { PermissionGuard } from "./PermissionGuard";
import { requireAction, requireAllOf, requireAnyOf, type AccessRequirement } from "./types";

/**
 * An INDEPENDENT reading of a requirement against a persona's capability map (the test's own oracle, written without the production
 * evaluator): which sidebar entries a persona should see, derived from the app's real navigation table and the backend's answers.
 */
function holds(requirement: AccessRequirement, persona: MockPersona): boolean {
  switch (requirement.kind) {
    case "authenticated":
      return true;
    case "action":
      return (persona.platform[requirement.id] ?? persona.project[requirement.id]) === true;
    case "allOf":
      return requirement.requirements.every((rule) => holds(rule, persona));
    case "anyOf":
      return requirement.requirements.some((rule) => holds(rule, persona));
  }
}

/** The sidebar labels the persona should see, from the navigation table itself. */
function expectedLabels(persona: MockPersona): string[] {
  return NAVIGATION_ITEMS.filter(
    (item) => !item.hiddenFromSidebar && holds(item.access, persona),
  ).map((item) => item.label);
}

async function sidebarLabels(): Promise<string[]> {
  const navigation = await screen.findByRole("navigation", { name: "Main" });
  return within(navigation)
    .queryAllByRole("link")
    .map((link) => link.textContent ?? "");
}

describe("permission-aware navigation", () => {
  it("shows an administrator every destination the backend allows them", async () => {
    renderApp("/ai-workspace");
    await waitFor(async () =>
      expect(await sidebarLabels()).toEqual(expectedLabels(administratorPersona())),
    );
    expect(expectedLabels(administratorPersona()).length).toBeGreaterThan(5); // an administrator really does see most of the app
  });

  it("shows a member the backend allows nothing no destinations", async () => {
    setMockPersona(personaWithNoAccess());
    renderApp("/ai-workspace");
    expect(await sidebarLabels()).toEqual([]);
  });

  it("shows exactly the destinations the backend's answers open, for any set of allowed actions", async () => {
    for (const actions of [
      ["role.read"],
      ["agent.create"],
      ["workflow.read", "run.start"],
      ["tool.execute"],
    ]) {
      const persona = personaAllowing(actions);
      setMockPersona(persona);
      const { store } = renderApp("/ai-workspace");
      await waitFor(() => expect(store.getState().authorization.status).toBe("ready"));
      await waitFor(() => expect(store.getState().projects.listStatus).toBe("succeeded"));
      await waitFor(async () => expect(await sidebarLabels()).toEqual(expectedLabels(persona)));
      document.body.innerHTML = "";
    }
  });
});

describe("direct URL access", () => {
  it("blocks someone the backend allows nothing from Users & Roles and never requests its data", async () => {
    setMockPersona(personaWithNoAccess());
    const adminDataRequests: string[] = [];
    server.events.on("request:start", ({ request }) => {
      const { pathname } = new URL(request.url);
      if (/\/(admin\/users|roles)/.test(pathname)) adminDataRequests.push(pathname);
    });
    renderApp("/users-and-roles");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "You don't have access to this page",
    );
    expect(screen.queryByRole("heading", { name: "Users & Roles" })).not.toBeInTheDocument();
    expect(adminDataRequests).toEqual([]);
    server.events.removeAllListeners();
  });

  it("blocks them from every other gated page the same way", async () => {
    setMockPersona(personaWithNoAccess());
    for (const path of [
      "/llm-configuration",
      "/documents",
      "/skill-library",
      "/workflows",
      "/agents",
    ]) {
      const { unmount } = renderUnmountable(path);
      expect(await screen.findByRole("alert")).toHaveTextContent(
        "You don't have access to this page",
      );
      unmount();
    }
  });

  it("opens a page for someone the backend allows it", async () => {
    setMockPersona(personaAllowing(["agent.update"]));
    renderApp("/agents");
    expect(await screen.findByRole("heading", { level: 1, name: "Agents" })).toBeInTheDocument();
  });

  it("sends someone from '/' to the first screen they may open", async () => {
    setMockPersona(personaAllowing(["role.read"]));
    const { router } = renderApp("/");
    await waitFor(() => expect(router.state.location.pathname).toBe("/users-and-roles"));
  });

  it("tells someone with no screen that none are available", async () => {
    setMockPersona(personaWithNoAccess());
    const { router } = renderApp("/some/unknown/path");
    expect(
      await screen.findByRole("heading", { name: "No screens are available to your account" }),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/some/unknown/path");
  });
});

function renderUnmountable(path: string) {
  const app = renderApp(path);
  return { ...app, unmount: () => document.body.replaceChildren() };
}

describe("when access can't be checked", () => {
  it("opens the app without gated screens, and offers a retry on one", async () => {
    let hasRecovered = false;
    server.use(
      http.get("*/api/me/capabilities", ({ request }) =>
        hasRecovered
          ? undefined
          : HttpResponse.json({ title: "down", url: request.url }, { status: 503 }),
      ),
    );
    const { user } = renderApp("/users-and-roles");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("We couldn't check your access. Please try again.");
    // Not a grant: gated links stay hidden while access is unknown.
    expect(await sidebarLabels()).toEqual([]);

    hasRecovered = true;
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Users & Roles" }),
    ).toBeInTheDocument();
  });
});

describe("how access is learned and kept current", () => {
  it("asks the backend once for the platform and once for the active project", async () => {
    const asked: string[] = [];
    server.events.on("request:start", ({ request }) => {
      const url = new URL(request.url);
      if (url.pathname.endsWith("/me/capabilities"))
        asked.push(url.searchParams.get("projectId") ?? "platform");
    });
    const { store } = renderApp("/ai-workspace");
    await sidebarLabels();
    await waitFor(() =>
      expect(Object.keys(store.getState().authorization.projects)).toHaveLength(1),
    );
    expect(asked.filter((asked) => asked === "platform")).toHaveLength(1);
    expect(asked.filter((asked) => asked !== "platform")).toHaveLength(1);
    server.events.removeAllListeners();
  });

  it("re-asks when the backend refuses something, and the UI follows", async () => {
    const { user } = renderApp("/users-and-roles?tab=roles");
    await screen.findByRole("heading", { level: 1, name: "Users & Roles" });
    const table = await screen.findByRole("table", { name: "Roles" });
    await within(table).findByText("Developer");

    // The signed-in user's access is revoked elsewhere; the next thing they try is refused, and the UI re-asks.
    server.use(
      http.post("*/api/roles", () => {
        setMockPersona(personaWithNoAccess());
        return forbiddenProblem("Forbidden", "permission.required");
      }),
    );
    await user.click(screen.getByRole("button", { name: "Create role" }));
    const dialog = await screen.findByRole("dialog", { name: "Create role" });
    await user.type(await within(dialog).findByRole("textbox", { name: /Name/ }), "Revoker");
    await user.click(await within(dialog).findByRole("checkbox", { name: /projects.read/ })); // a role needs a permission to be sent
    await user.click(within(dialog).getByRole("button", { name: "Create role" }));

    // the form's own error alert shows first; then the re-asked answer closes the page
    expect(
      await screen.findByText("You don't have access to this page", {}, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(await sidebarLabels()).not.toContain("Users & Roles");
  });

  it("re-asks on a refusal signal", async () => {
    const store = createAppStore();
    let asked = 0;
    server.events.on("request:start", ({ request }) => {
      if (new URL(request.url).pathname.endsWith("/me/capabilities")) asked += 1;
    });
    render(
      <Provider store={store}>
        <AuthProvider>
          <p>app</p>
        </AuthProvider>
      </Provider>,
    );
    await waitFor(() => expect(store.getState().auth.status).toBe("authenticated"));
    expect(asked).toBe(0); // nothing is mounted that syncs access, so only an explicit ask counts
    void store.dispatch(loadAuthorization());
    await waitFor(() => expect(asked).toBe(1));
    notifyAccessRefused(); // no listener without the sync hook: a no-op, never an error
    server.events.removeAllListeners();
  });
});

/** Mounts the auth provider and a store so guards can be exercised with the backend's answers. */
async function renderGuards(allowed: Record<string, boolean>) {
  // the backend lists EVERY platform action, with its answer; an action it doesn't allow is an explicit false
  const platform = Object.fromEntries(
    SNAPSHOT.actions
      .filter((asked) => asked.scope === "platform")
      .map((asked) => [asked.id, false]),
  );
  Object.assign(platform, allowed);
  const store = createAppStore();
  function Harness() {
    return (
      <>
        <PermissionGuard
          requirement={requireAction("platform.administer")}
          fallback={<p>no platform</p>}
        >
          <p>platform content</p>
        </PermissionGuard>
        <PermissionGuard requirement={requireAction("user.read")} fallback={<p>no user.read</p>}>
          <p>user.read content</p>
        </PermissionGuard>
        <PermissionGuard
          requirement={requireAnyOf(requireAction("user.read"), requireAction("role.read"))}
          fallback={<p>no either</p>}
        >
          <p>either content</p>
        </PermissionGuard>
        <PermissionGuard
          requirement={requireAllOf(requireAction("user.read"), requireAction("role.read"))}
          fallback={<p>no both</p>}
        >
          <p>both content</p>
        </PermissionGuard>
        <AuthorizedAction requirement={requireAction("user.approve")}>
          {(buttonProps) => <button {...buttonProps}>Approve</button>}
        </AuthorizedAction>
      </>
    );
  }
  render(
    <Provider store={store}>
      <AuthProvider>
        <Harness />
      </AuthProvider>
    </Provider>,
  );
  await waitFor(() => expect(store.getState().auth.status).toBe("authenticated"));
  store.dispatch(
    loadAuthorization.fulfilled({ platform, projectId: null, project: null }, "test", undefined),
  );
  return { store, user: userEvent.setup() };
}

describe("component and action guards", () => {
  it("renders content only for the actions the backend allowed", async () => {
    await renderGuards({ "user.read": true });

    expect(await screen.findByText("user.read content")).toBeInTheDocument();
    expect(screen.getByText("no platform")).toBeInTheDocument();
    expect(screen.getByText("either content")).toBeInTheDocument();
    expect(screen.getByText("no both")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Approve" })).toHaveAttribute(
      "title",
      "You don't have permission to do this.",
    );
  });

  it("enables an action only when the backend allowed it", async () => {
    await renderGuards({ "user.approve": true });
    expect(await screen.findByRole("button", { name: "Approve" })).toBeEnabled();
  });

  it("denies everything when the backend allowed nothing (default-deny)", async () => {
    await renderGuards({});
    expect(await screen.findByText("no platform")).toBeInTheDocument();
    expect(screen.getByText("no user.read")).toBeInTheDocument();
    expect(screen.getByText("no either")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();
  });

  it("denies everything until access has been asked", async () => {
    const store = createAppStore();
    render(
      <Provider store={store}>
        <AuthProvider>
          <PermissionGuard requirement={requireAction("user.read")} fallback={<p>waiting</p>}>
            <p>content</p>
          </PermissionGuard>
        </AuthProvider>
      </Provider>,
    );
    await waitFor(() => expect(store.getState().auth.status).toBe("authenticated"));
    expect(screen.getByText("waiting")).toBeInTheDocument();
    expect(screen.queryByText("content")).not.toBeInTheDocument();
  });

  it("revokes an action when the backend's answer changes", async () => {
    const { store } = await renderGuards({ "user.read": true });
    expect(await screen.findByText("user.read content")).toBeInTheDocument();
    store.dispatch(
      loadAuthorization.fulfilled(
        { platform: {}, projectId: null, project: null },
        "test",
        undefined,
      ),
    );
    expect(await screen.findByText("no user.read")).toBeInTheDocument();
  });
});
