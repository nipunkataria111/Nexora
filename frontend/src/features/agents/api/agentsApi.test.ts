import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it } from "vitest";
import { MOCK_PRIMARY_PROJECT_ID } from "../../../test/mocks/projectsMockData";
import { server } from "../../../test/server";
import { readRagApiBaseUrl } from "../../tools/ragSearchTool";
import { normalizeSkillDetail } from "../../skills";
import type { AgentDetail, AgentFormValues } from "../types";
import {
  buildAgentPayload,
  fetchAgentDetail,
  normalizeAgentDetail,
  saveAgentSkillCopy,
  updateAgent,
} from "./agentsApi";

function toFormValues(agent: AgentDetail): AgentFormValues {
  return {
    name: agent.name,
    description: agent.description,
    llmConfigurationId: agent.llmConfigurationId,
    modelName: agent.modelName,
    skillId: agent.skills[0]?.id ?? "",
    instructions: agent.backendSettings.instructions,
    maxTokens: agent.backendSettings.maxTokens?.toString() ?? "",
    maxRunTokens: agent.backendSettings.maxRunTokens?.toString() ?? "",
    maxRunCost: agent.backendSettings.maxCost?.toString() ?? "",
    maxTurns: agent.backendSettings.maxTurns?.toString() ?? "",
    maxToolCalls: agent.backendSettings.maxToolCalls?.toString() ?? "",
    contextTokens: "",
    temperature: "",
    topP: "",
    toolIds: agent.toolIds,
  };
}

/** Records the method and path of every request, and the body of each agent PUT. */
function recordRequests() {
  const requests: string[] = [];
  const agentPutBodies: Array<Record<string, unknown>> = [];
  server.events.on("request:start", async ({ request }) => {
    const { pathname } = new URL(request.url);
    requests.push(`${request.method} ${pathname}`);
    if (request.method === "PUT" && pathname.includes("/agents/")) {
      agentPutBodies.push((await request.clone().json()) as Record<string, unknown>);
    }
  });
  return { requests, agentPutBodies };
}

afterEach(() => server.events.removeAllListeners());

describe("agent skills", () => {
  const COPY_ID = "agent-agent-1-8f9b2a9683764468";
  const withOwnCopy = {
    id: "agent-1",
    skills: [COPY_ID, "skill-b"],
    skillNames: ["skill-a", "Story Writing"],
  };

  it("reads an agent's own copy by its id, with the library skill it was copied from", () => {
    expect(normalizeAgentDetail(withOwnCopy).skills).toEqual([
      { id: COPY_ID, baseSkillId: "skill-a", name: "", isAgentSpecificCopy: true },
      { id: "skill-b", baseSkillId: "skill-b", name: "Story Writing", isAgentSpecificCopy: false },
    ]);
  });

  it("leaves a skill unnamed when the backend gives no name, or only its id", () => {
    expect(
      normalizeAgentDetail({
        id: "agent-1",
        skills: ["skill-a", "skill-b"],
        skillNames: ["skill-a"],
      }).skills,
    ).toEqual([
      { id: "skill-a", baseSkillId: "skill-a", name: "", isAgentSpecificCopy: false },
      { id: "skill-b", baseSkillId: "skill-b", name: "", isAgentSpecificCopy: false },
    ]);
  });

  it("recognises a copy whose original the response doesn't give, and keeps it on save", () => {
    const agent = normalizeAgentDetail({ id: "agent-1", skills: [COPY_ID], skillNames: [] });
    expect(agent.skills).toEqual([
      { id: COPY_ID, baseSkillId: "", name: "", isAgentSpecificCopy: true },
    ]);
    // The form then refers to the copy by its own id, and saving sends it back.
    const formValues = toFormValues(agent);
    expect(buildAgentPayload(formValues, "active", agent).skills).toEqual([COPY_ID]);
  });

  it("keeps the agent's own copy when its original is still the chosen skill", () => {
    const existingAgent = normalizeAgentDetail(withOwnCopy);
    const formValues = { ...toFormValues(existingAgent), skillId: "skill-a" };
    expect(buildAgentPayload(formValues, "active", existingAgent).skills).toEqual([
      COPY_ID,
      "skill-b",
    ]);
    expect(
      buildAgentPayload({ ...formValues, skillId: "skill-c" }, "active", existingAgent).skills,
    ).toEqual(["skill-c", "skill-b"]);
  });

  it("saves the agent's own copy under the id the agent lists it by", async () => {
    const { requests } = recordRequests();
    server.use(
      http.put("*/api/projects/:projectId/agents/:agentId/skills/:skillId", () =>
        HttpResponse.json({}),
      ),
    );

    await saveAgentSkillCopy(
      MOCK_PRIMARY_PROJECT_ID,
      "agent-1",
      COPY_ID,
      normalizeSkillDetail({
        id: "skill-a",
        name: "PRD Analysis",
        version: "1.0.0",
        body: "# PRD",
      }),
      { baseSkillId: "skill-a", baseSkillVersion: "1.0.0", files: [] },
    );

    expect(requests).toContain(
      `PUT /api/projects/${MOCK_PRIMARY_PROJECT_ID}/agents/agent-1/skills/${COPY_ID}`,
    );
  });
});

describe("agent tools", () => {
  it("reads the agent's tool ids", () => {
    expect(
      normalizeAgentDetail({ id: "agent-1", tools: ["tool-a", 7, "", "tool-b"] }).toolIds,
    ).toEqual(["tool-a", "tool-b"]);
  });

  it("sends exactly the agent's mapped tools, adding none", () => {
    const existingAgent = normalizeAgentDetail({ id: "agent-1", tools: ["tool-a", "tool-rag"] });
    const formValues = toFormValues(existingAgent);
    expect(buildAgentPayload(formValues, "active", existingAgent).tools).toEqual([
      "tool-a",
      "tool-rag",
    ]);
    expect(
      buildAgentPayload({ ...formValues, toolIds: ["tool-a"] }, "active", existingAgent).tools,
    ).toEqual(["tool-a"]);
    expect(buildAgentPayload({ ...formValues, toolIds: [] }, "active", null).tools).toEqual([]);
  });

  it("saves an agent without creating, updating or attaching any tool", async () => {
    const agent = await fetchAgentDetail(MOCK_PRIMARY_PROJECT_ID, "agent-prd-analyst");
    const { requests, agentPutBodies } = recordRequests();

    const savedAgent = await updateAgent(
      MOCK_PRIMARY_PROJECT_ID,
      agent,
      toFormValues(agent),
      "active",
    );

    expect(requests.filter((request) => request.includes("/tools"))).toEqual([]);
    expect(agentPutBodies.map((body) => body.tools)).toEqual([agent.toolIds]);
    expect(savedAgent.toolIds).toEqual(agent.toolIds);
  });
});

describe("RAG API", () => {
  it("only accepts an http(s) base URL, without a trailing slash", () => {
    expect(readRagApiBaseUrl(" https://rag.example.com/ ")).toBe("https://rag.example.com");
    expect(readRagApiBaseUrl("$(VITE_RAG_API_BASE_URL)")).toBe("");
    expect(readRagApiBaseUrl("  ")).toBe("");
  });
});
