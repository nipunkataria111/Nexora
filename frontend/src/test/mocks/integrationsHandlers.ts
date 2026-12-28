import { delay, http, HttpResponse } from "msw";
import {
  API_PREFIX,
  conflictProblem,
  notFoundProblem,
  nowIso,
  readJsonBody,
  readString,
  validationProblem,
} from "./mockHttp";
import { lookupMockProject } from "./projectsHandlers";

/** Mirrors the backend's integration descriptor. */
export const MOCK_INTEGRATION_DESCRIPTOR = {
  authTypes: [
    { type: "none", label: "No authentication", description: "No credential.", fields: [] },
    {
      type: "bearer",
      label: "Bearer token",
      description: "Sent as a bearer token.",
      fields: [{ name: "token", label: "Token", input: "secret", maxLength: 8192, maxItems: null }],
    },
    {
      type: "headers",
      label: "Custom headers",
      description: "Sent with every request.",
      fields: [
        { name: "headers", label: "Headers", input: "headers", maxLength: 8192, maxItems: 2 },
      ],
    },
    {
      type: "basic",
      label: "E-mail or user name + API token",
      description: "The Authorization header is built for you.",
      fields: [
        {
          name: "username",
          label: "E-mail or user name",
          input: "text",
          maxLength: 256,
          maxItems: null,
        },
        { name: "token", label: "API token", input: "secret", maxLength: 8192, maxItems: null },
      ],
    },
    {
      type: "entra",
      label: "Microsoft Entra ID (sign in)",
      description: "Each person signs in with their Microsoft work account.",
      fields: [
        {
          name: "microsoft",
          label: "Microsoft account",
          input: "oauth",
          maxLength: 0,
          maxItems: null,
        },
      ],
    },
  ],
  credentialScopes: ["user"],
  maxAliasLength: 24,
  maxTimeoutSeconds: 30,
  operationTimeoutSeconds: 120,
  review: {
    effects: ["compute", "destructive", "external", "read"],
    approvalRequiredEffects: ["destructive", "external"],
    effectsRefusedForDestructive: ["compute", "read"],
    maxRetries: 5,
    maxRetryDelaySeconds: 60,
  },
};

interface MockDefinition {
  id: string;
  version: number;
  description: string;
  inputSchema: Record<string, unknown>;
  outputSchema: null;
  annotations: Record<string, boolean>;
  reviewState: string;
}

export interface MockCatalogTool {
  id: string;
  remoteName: string;
  status: string;
  rejectionReason: string | null;
  unavailableReason: string | null;
  toolId: string | null;
  toolName: string | null;
  assignedAgents: number;
  policy: Record<string, unknown> | null;
  current: MockDefinition | null;
  approved: MockDefinition | null;
  changedFields: string[];
}

export interface MockIntegration {
  id: string;
  name: string;
  alias: string;
  url: string;
  authType: string;
  enabled: boolean;
  timeoutSeconds: number | null;
  state: string;
  problem: string | null;
  lastError: string | null;
  /** The signed-in user's own credential. */
  credential: { state: string; updatedAt: string } | null;
  version: number;
  tools: MockCatalogTool[];
}

let integrations: MockIntegration[] = [];
/** Request bodies that carried a credential, for tests to inspect. */
export let receivedCredentials: Record<string, unknown>[] = [];

export function resetIntegrationsMockDatabase(): void {
  integrations = [];
  receivedCredentials = [];
}

export function mockDefinition(overrides: Partial<MockDefinition> = {}): MockDefinition {
  return {
    id: crypto.randomUUID(),
    version: 1,
    description: "Searches issues.",
    inputSchema: { type: "object", properties: { query: { type: "string" } } },
    outputSchema: null,
    annotations: {},
    reviewState: "pending",
    ...overrides,
  };
}

export function mockCatalogTool(overrides: Partial<MockCatalogTool> = {}): MockCatalogTool {
  return {
    id: crypto.randomUUID(),
    remoteName: "search_issues",
    status: "pending_review",
    rejectionReason: null,
    unavailableReason: "definition_not_approved",
    toolId: null,
    toolName: null,
    assignedAgents: 0,
    policy: null,
    current: mockDefinition(),
    approved: null,
    changedFields: [],
    ...overrides,
  };
}

export function seedMockIntegration(overrides: Partial<MockIntegration> = {}): MockIntegration {
  const integration: MockIntegration = {
    id: crypto.randomUUID(),
    name: "Team Tracker",
    alias: "team-tracker",
    url: "https://tracker.example.com/mcp",
    authType: "none",
    enabled: true,
    timeoutSeconds: null,
    state: "connected",
    problem: null,
    lastError: null,
    credential: null,
    version: 1,
    tools: [],
    ...overrides,
  };
  integrations = [...integrations, integration];
  return integration;
}

function present(integration: MockIntegration) {
  const { tools, ...fields } = integration;
  const toolCounts: Record<string, number> = {};
  tools.forEach((tool) => {
    toolCounts[tool.status] = (toolCounts[tool.status] ?? 0) + 1;
  });
  return {
    ...fields,
    credentialScope: "user",
    protocolVersion: null,
    lastErrorAt: null,
    lastTestedAt: null,
    lastSyncedAt: null,
    toolCounts,
    createdAt: nowIso(),
    updatedAt: nowIso(),
  };
}

function find(integrationId: unknown): MockIntegration | undefined {
  return integrations.find((integration) => integration.id === integrationId);
}

const COLLECTION = `${API_PREFIX}/projects/:projectId/integrations`;
const ITEM = `${COLLECTION}/:integrationId`;

export const integrationsHandlers = [
  http.get(`${COLLECTION}/auth-types`, () => HttpResponse.json(MOCK_INTEGRATION_DESCRIPTOR)),

  http.get(COLLECTION, async ({ params }) => {
    if (!lookupMockProject(String(params.projectId))) return notFoundProblem();
    await delay(50);
    return HttpResponse.json(integrations.map(present));
  }),

  http.post(COLLECTION, async ({ request }) => {
    const body = await readJsonBody(request);
    const name = readString(body, "name");
    if (integrations.some((integration) => integration.name === name)) {
      return conflictProblem(
        "an integration with that name or alias already exists in this project",
      );
    }
    const authType = readString(body, "authType");
    const created = seedMockIntegration({
      name,
      url: readString(body, "url"),
      alias: readString(body, "alias") || name.toLowerCase().replace(/[^a-z0-9]+/g, "-"),
      authType,
      state: "unverified",
      problem: authType === "none" ? "not_connected" : "credential_unavailable",
    });
    return HttpResponse.json(present(created), { status: 201 });
  }),

  http.get(ITEM, ({ params }) => {
    const integration = find(params.integrationId);
    return integration ? HttpResponse.json(present(integration)) : notFoundProblem();
  }),

  http.patch(ITEM, async ({ params, request }) => {
    const integration = find(params.integrationId);
    if (!integration) return notFoundProblem();
    if (request.headers.get("If-Match") !== `"${integration.version}"`) {
      return validationProblem({ name: "The integration was modified by someone else." });
    }
    Object.assign(integration, await readJsonBody(request), { version: integration.version + 1 });
    return HttpResponse.json(present(integration));
  }),

  http.delete(ITEM, ({ params }) => {
    const integration = find(params.integrationId);
    if (!integration) return notFoundProblem();
    if (integration.tools.some((tool) => tool.assignedAgents > 0)) {
      return conflictProblem("agents still use tools of this integration; remove them first");
    }
    integrations = integrations.filter((known) => known !== integration);
    return new HttpResponse(null, { status: 204 });
  }),

  http.put(`${ITEM}/my-credential`, async ({ params, request }) => {
    const integration = find(params.integrationId);
    if (!integration) return notFoundProblem();
    receivedCredentials = [...receivedCredentials, await readJsonBody(request)];
    integration.credential = { state: "active", updatedAt: nowIso() };
    integration.problem = integration.state === "connected" ? null : "not_connected";
    return new HttpResponse(null, { status: 204 });
  }),

  http.post(`${ITEM}/my-credential/microsoft-sign-in`, ({ params }) => {
    const integration = find(params.integrationId);
    if (!integration) return notFoundProblem();
    return HttpResponse.json({
      authorizationUrl: `https://login.microsoftonline.com/tenant/oauth2/v2.0/authorize?state=${integration.id}`,
    });
  }),

  http.delete(`${ITEM}/my-credential`, ({ params }) => {
    const integration = find(params.integrationId);
    if (!integration) return notFoundProblem();
    if (integration.credential) integration.credential.state = "revoked";
    integration.problem = "credential_unavailable";
    return new HttpResponse(null, { status: 204 });
  }),

  http.post(`${ITEM}/test`, ({ params }) => {
    const integration = find(params.integrationId);
    if (!integration) return notFoundProblem();
    const isUsable = integration.authType === "none" || integration.credential?.state === "active";
    integration.state = isUsable ? "connected" : "error";
    integration.problem = isUsable ? null : "credential_unavailable";
    integration.lastError = isUsable ? null : "mcp.authorization_required";
    return HttpResponse.json({
      ok: isUsable,
      errorCode: integration.lastError,
      toolCount: isUsable ? integration.tools.length : 0,
      rejectedCount: 0,
      protocolVersion: null,
    });
  }),

  http.post(`${ITEM}/sync`, ({ params }) => {
    const integration = find(params.integrationId);
    if (!integration) return notFoundProblem();
    const added = integration.tools.length === 0 ? 1 : 0;
    if (added) integration.tools = [mockCatalogTool()];
    integration.state = "connected";
    integration.problem = null;
    return HttpResponse.json({
      added,
      changed: 0,
      returned: 0,
      missing: 0,
      invalid: 0,
      unchanged: integration.tools.length - added,
      protocolVersion: null,
    });
  }),

  http.post(`${ITEM}/disconnect`, ({ params }) => {
    const integration = find(params.integrationId);
    if (!integration) return notFoundProblem();
    integration.state = "disconnected";
    integration.problem = "disconnected";
    if (integration.credential) integration.credential.state = "revoked";
    return HttpResponse.json(present(integration));
  }),

  http.get(`${ITEM}/tools`, ({ params }) => {
    const integration = find(params.integrationId);
    return integration ? HttpResponse.json(integration.tools) : notFoundProblem();
  }),

  http.post(`${ITEM}/tools/:catalogToolId/:action`, async ({ params, request }) => {
    const integration = find(params.integrationId);
    const tool = integration?.tools.find((known) => known.id === params.catalogToolId);
    if (!tool?.current) return notFoundProblem();
    if (params.action === "approve") {
      const { definitionId, ...policy } = await readJsonBody(request);
      if (definitionId !== tool.current.id) {
        return conflictProblem("the tool definition changed; review the current one");
      }
      tool.current.reviewState = "approved";
      Object.assign(tool, {
        status: "inactive",
        unavailableReason: "tool_inactive",
        approved: tool.current,
        policy,
        toolId: tool.toolId ?? crypto.randomUUID(),
        toolName: tool.toolName ?? `team-tracker__${tool.remoteName}`,
        changedFields: [],
      });
    } else if (params.action === "reject") {
      tool.current.reviewState = "rejected";
      tool.status = "rejected";
    } else {
      const isActive = params.action === "activate";
      tool.status = isActive ? "active" : "inactive";
      tool.unavailableReason = isActive ? null : "tool_inactive";
    }
    return HttpResponse.json(tool);
  }),
];
