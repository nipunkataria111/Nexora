import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { server } from "../../../test/server";
import { fetchProjectDetail } from "./projectConfigurationApi";

const PROJECT_ID = "project-available-agents";
const PROJECT = { id: PROJECT_ID, name: "Demo", description: "", status: "active" };
const page = (items: unknown[]) => HttpResponse.json({ items, page: { nextCursor: null } });
const agent = (id: string, status: string) => ({ id, name: id, description: "", status });

describe("fetchProjectDetail", () => {
  it("makes the project's active agents the available ones (the backend sends no list)", async () => {
    server.use(
      http.get(`*/projects/${PROJECT_ID}`, () => HttpResponse.json(PROJECT)),
      http.get("*/projects", () => page([PROJECT])),
      http.get(`*/projects/${PROJECT_ID}/members`, () => page([])),
      http.get(`*/projects/${PROJECT_ID}/workflows`, () => page([])),
      http.get(`*/projects/${PROJECT_ID}/agents`, () =>
        page([agent("agent-on", "active"), agent("agent-off", "inactive")]),
      ),
      http.get(`*/projects/${PROJECT_ID}/agents/:agentId/skills`, () => page([])),
    );

    const detail = await fetchProjectDetail(PROJECT_ID);

    expect(detail.availableAgentIds).toEqual(["agent-on"]);
  });
});
