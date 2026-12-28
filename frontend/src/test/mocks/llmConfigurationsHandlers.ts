import { delay, http, HttpResponse } from "msw";
import {
  API_PREFIX,
  notFoundProblem,
  nowIso,
  readJsonBody,
  readString,
  validationProblem,
} from "./mockHttp";

/** Mirrors the backend's `LlmConfigurationResponse` (the stored key itself is never returned). */
export interface MockLlmConfiguration {
  id: string;
  name: string;
  providerName: string;
  baseUrl: string;
  hasApiKey: boolean;
  modelsPath: string | null;
  apiKeyHeader: string | null;
  apiKeyPrefix: string | null;
  additionalHeaders: Record<string, string> | null;
  createdAt: string;
  updatedAt: string;
}

function buildConfiguration(
  id: string,
  providerName: string,
  baseUrl: string,
): MockLlmConfiguration {
  return {
    id,
    name: providerName,
    providerName,
    baseUrl,
    hasApiKey: true,
    modelsPath: null,
    apiKeyHeader: null,
    apiKeyPrefix: null,
    additionalHeaders: null,
    createdAt: "2026-10-01T09:00:00Z",
    updatedAt: "2026-10-01T09:00:00Z",
  };
}

export const MOCK_LLM_IDS = {
  azureEastUs: "3f1c2a10-0000-4000-8000-000000000001",
  anthropic: "3f1c2a10-0000-4000-8000-000000000002",
  bedrock: "3f1c2a10-0000-4000-8000-000000000003",
  azureDev: "3f1c2a10-0000-4000-8000-000000000004",
} as const;

function createSeedLlmConfigurations(): MockLlmConfiguration[] {
  return [
    buildConfiguration(
      MOCK_LLM_IDS.azureEastUs,
      "Azure OpenAI",
      "https://nexora-eastus.openai.azure.com",
    ),
    buildConfiguration(MOCK_LLM_IDS.anthropic, "Anthropic", "https://api.anthropic.com"),
    buildConfiguration(
      MOCK_LLM_IDS.bedrock,
      "AWS Bedrock",
      "https://bedrock-runtime.us-east-1.amazonaws.com",
    ),
    buildConfiguration(
      MOCK_LLM_IDS.azureDev,
      "Azure OpenAI",
      "https://nexora-dev.openai.azure.com",
    ),
  ];
}

let llmConfigurations = createSeedLlmConfigurations();

export function resetLlmConfigurationsMockDatabase(): void {
  llmConfigurations = createSeedLlmConfigurations();
}

/** Lets other mocks validate `llmId` references. */
export function lookupMockLlmConfiguration(configurationId: string) {
  return llmConfigurations.find((candidate) => candidate.id === configurationId) ?? null;
}

/** How the key is sent, and where models are listed. Empty strings are stored as null. */
function readKeyOptions(body: Record<string, unknown>) {
  return {
    apiKeyHeader: readString(body, "apiKeyHeader") || null,
    apiKeyPrefix: readString(body, "apiKeyPrefix"),
    modelsPath: readString(body, "modelsPath") || null,
  };
}

function validateConnection(body: Record<string, unknown>, requireApiKey: boolean) {
  const fieldErrors: Record<string, string> = {};
  if (!readString(body, "providerName")) fieldErrors.providerName = "Provider is required.";
  if (!readString(body, "baseUrl").startsWith("https://")) {
    fieldErrors.baseUrl = "Base URL must be an https:// URL.";
  }
  const apiKey = readString(body, "apiKey");
  if ((requireApiKey && !apiKey) || (apiKey && apiKey.length < 8)) {
    fieldErrors.apiKey = "API key must be at least 8 characters.";
  }
  return fieldErrors;
}

/** The mock "provider" rejects keys containing "invalid", as a real provider's 401 would. */
function simulateConnectionTest(apiKey: string) {
  return apiKey.includes("invalid")
    ? { succeeded: false, statusCode: 401, message: "Unauthorized" }
    : { succeeded: true, statusCode: 200, message: "Connection succeeded." };
}

/** `LlmModelResponse`s a provider offers, keyed by provider name. */
const MODELS_BY_PROVIDER: Record<string, Array<{ id: string; name: string }>> = {
  "Azure OpenAI": [
    { id: "gpt-4.1", name: "GPT-4.1" },
    { id: "gpt-4.1-mini", name: "GPT-4.1 mini" },
    { id: "gpt-4o", name: "GPT-4o" },
    { id: "o3-mini", name: "o3-mini" },
  ],
  Anthropic: [
    { id: "claude-sonnet-5", name: "Claude Sonnet 5" },
    { id: "claude-opus-5", name: "Claude Opus 5" },
    { id: "claude-haiku-5", name: "Claude Haiku 5" },
  ],
  "AWS Bedrock": [
    { id: "anthropic.claude-sonnet-5", name: "Claude Sonnet 5 (Bedrock)" },
    { id: "amazon.nova-pro", name: "Nova Pro" },
  ],
};

function listModels(providerName: string) {
  return (MODELS_BY_PROVIDER[providerName] ?? []).map((model) => ({
    ...model,
    provider: providerName,
  }));
}

const RESOURCE = `${API_PREFIX}/admin/llm-configurations`;

export const llmConfigurationsHandlers = [
  http.get(RESOURCE, async () => {
    await delay(150);
    return HttpResponse.json(llmConfigurations);
  }),

  http.post(`${RESOURCE}/test-connection`, async ({ request }) => {
    const body = await readJsonBody(request);
    const fieldErrors = validateConnection(body, true);
    if (Object.keys(fieldErrors).length > 0) return validationProblem(fieldErrors);
    await delay(600);
    return HttpResponse.json(simulateConnectionTest(readString(body, "apiKey")));
  }),

  http.post(`${RESOURCE}/models`, async ({ request }) => {
    const body = await readJsonBody(request);
    const fieldErrors = validateConnection(body, true);
    if (Object.keys(fieldErrors).length > 0) return validationProblem(fieldErrors);
    await delay(300);
    return HttpResponse.json(listModels(readString(body, "providerName")));
  }),

  http.get(`${RESOURCE}/:configurationId/models`, async ({ params }) => {
    const configuration = lookupMockLlmConfiguration(String(params.configurationId));
    if (!configuration) return notFoundProblem();
    await delay(250);
    return HttpResponse.json(listModels(configuration.providerName));
  }),

  http.get(`${RESOURCE}/:configurationId`, async ({ params }) => {
    await delay(120);
    const configuration = lookupMockLlmConfiguration(String(params.configurationId));
    return configuration ? HttpResponse.json(configuration) : notFoundProblem();
  }),

  http.post(RESOURCE, async ({ request }) => {
    const body = await readJsonBody(request);
    const fieldErrors = validateConnection(body, true);
    if (!readString(body, "name")) fieldErrors.name = "Name is required.";
    if (Object.keys(fieldErrors).length > 0) return validationProblem(fieldErrors);
    await delay(300);
    const createdConfiguration: MockLlmConfiguration = {
      ...buildConfiguration(
        crypto.randomUUID(),
        readString(body, "providerName"),
        readString(body, "baseUrl"),
      ),
      ...readKeyOptions(body),
      name: readString(body, "name"),
      createdAt: nowIso(),
      updatedAt: nowIso(),
    };
    llmConfigurations = [...llmConfigurations, createdConfiguration];
    return HttpResponse.json(createdConfiguration);
  }),

  http.put(`${RESOURCE}/:configurationId`, async ({ params, request }) => {
    const existingConfiguration = lookupMockLlmConfiguration(String(params.configurationId));
    if (!existingConfiguration) return notFoundProblem();
    const body = await readJsonBody(request);
    const fieldErrors = validateConnection(body, false);
    if (Object.keys(fieldErrors).length > 0) return validationProblem(fieldErrors);
    await delay(300);
    const updatedConfiguration: MockLlmConfiguration = {
      ...existingConfiguration,
      name: readString(body, "name") || existingConfiguration.name,
      providerName: readString(body, "providerName"),
      baseUrl: readString(body, "baseUrl"),
      ...readKeyOptions(body),
      hasApiKey: existingConfiguration.hasApiKey || Boolean(readString(body, "apiKey")),
      updatedAt: nowIso(),
    };
    llmConfigurations = llmConfigurations.map((candidate) =>
      candidate.id === updatedConfiguration.id ? updatedConfiguration : candidate,
    );
    return HttpResponse.json(updatedConfiguration);
  }),

  http.delete(`${RESOURCE}/:configurationId`, async ({ params }) => {
    if (!lookupMockLlmConfiguration(String(params.configurationId))) return notFoundProblem();
    await delay(200);
    llmConfigurations = llmConfigurations.filter(
      (candidate) => candidate.id !== params.configurationId,
    );
    return new HttpResponse(null, { status: 200 });
  }),

  http.post(`${RESOURCE}/:configurationId/test-connection`, async ({ params }) => {
    if (!lookupMockLlmConfiguration(String(params.configurationId))) return notFoundProblem();
    await delay(600);
    return HttpResponse.json(simulateConnectionTest("stored-key"));
  }),
];
