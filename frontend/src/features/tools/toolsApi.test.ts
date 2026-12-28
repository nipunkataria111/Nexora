import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { server } from "../../test/server";
import { fetchTools as fetchToolSummaries } from "./api/toolsApi";
import { fetchTools, saveTool } from "./toolsApi";

const INTEGRATION_TOOL = {
  id: "t1",
  name: "tracker__search",
  kind: "mcp",
  effect: "read",
  integration: { id: "i1", name: "Tracker", available: false, unavailableReason: "disconnected" },
};

describe("tools of integrations", () => {
  it("are read with where they come from and why they can't run", async () => {
    server.use(
      http.get("*/api/projects/p1/tools", ({ request }) =>
        HttpResponse.json(
          new URL(request.url).searchParams.has("limit")
            ? { items: [INTEGRATION_TOOL], page: {} }
            : [INTEGRATION_TOOL],
        ),
      ),
    );
    const expected = {
      id: "i1",
      name: "Tracker",
      isAvailable: false,
      isAssignable: false,
      unavailableReason: "disconnected",
    };
    const [record] = await fetchTools("p1");
    const [summary] = await fetchToolSummaries("p1");
    expect(record.integration).toEqual(expected);
    expect(summary.integration).toEqual(expected);
  });

  it("are never sent back as part of a saved tool", async () => {
    let sentBody: Record<string, unknown> = {};
    server.use(
      http.put("*/api/projects/p1/tools/t2", async ({ request }) => {
        sentBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ id: "t2", name: "rest" });
      }),
      http.get("*/api/projects/p1/tools", () => HttpResponse.json([{ id: "t2", name: "rest" }])),
    );
    const [restTool] = await fetchTools("p1");
    await saveTool("p1", restTool, restTool.id);
    expect(sentBody).not.toHaveProperty("integration");
    expect(sentBody).toHaveProperty("name", "rest");
  });

  it("report a list that can't be read", async () => {
    server.use(
      http.get("*/api/projects/p1/tools", () =>
        HttpResponse.json({ detail: "x" }, { status: 500 }),
      ),
    );
    await expect(fetchTools("p1")).rejects.toMatchObject({ code: "SERVER_ERROR" });
  });
});
