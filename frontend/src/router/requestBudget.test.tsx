import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { renderApp } from "../test/renderApp";
import { server } from "../test/server";

/** Every built screen, with the heading that shows it has loaded. */
const SCREENS: Array<[route: string, heading: string]> = [
  ["/llm-configuration", "LLM Configuration"],
  ["/agents", "Agents"],
  ["/agents/agent-prd-analyst", "PRD Analyst Agent"],
  ["/agents/new", "Create agent"],
  ["/workflows", "Workflows"],
  ["/workflows/workflow-prd-to-backlog", "PRD to Backlog"],
  ["/history", "History"],
  ["/documents", "Documents"],
  ["/skill-library", "Skill Library"],
  ["/skill-library/skill-prd-analysis", "PRD Analysis"],
  ["/skill-library/skill-prd-analysis/edit", "PRD Analysis"],
  ["/project-configuration", "Project Configuration"],
  ["/project-configuration/new", "Add Project"],
  ["/project-configuration/project-healthcare-claims", "Healthcare Claims Platform"],
  ["/project-configuration/project-healthcare-claims/overview", "Healthcare Claims Platform"],
];

/** Lets late requests (lists, per-row data) start before counting. */
const SETTLE_MS = 1000;

describe("request budget", () => {
  afterEach(() => server.events.removeAllListeners());

  it.each(SCREENS)("%s loads without requesting anything twice", async (route, heading) => {
    const requests: string[] = [];
    server.events.on("request:start", ({ request }) => {
      const url = new URL(request.url);
      requests.push(`${request.method} ${url.pathname}${url.search}`);
    });
    renderApp(route);
    await screen.findByRole("heading", { level: 1, name: heading });
    await new Promise((resolve) => setTimeout(resolve, SETTLE_MS));

    const duplicates = requests.filter((request, index) => requests.indexOf(request) !== index);
    expect(duplicates).toEqual([]);
  });

  it("only asks for users and roles where they're used", async () => {
    const requests: string[] = [];
    server.events.on("request:start", ({ request }) => {
      requests.push(new URL(request.url).pathname);
    });
    renderApp("/project-configuration/project-healthcare-claims");
    await screen.findByRole("heading", { level: 1, name: "Healthcare Claims Platform" });
    await new Promise((resolve) => setTimeout(resolve, SETTLE_MS));

    // Viewing a project needs neither: they load when Domain & PM or Members is edited.
    expect(requests).not.toContain("/api/admin/users");
    expect(requests).not.toContain("/api/roles");
  });
});
