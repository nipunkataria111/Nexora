import { describe, expect, it } from "vitest";
import {
  buildLlmConfigurationPayload,
  normalizeConnectionTestResult,
  normalizeLlmConfigurationDetail,
  normalizeLlmConfigurationSummary,
  STORED_API_KEY_PLACEHOLDER,
  toBackendProvider,
} from "./llmConfigurationsApi";
import type { LlmConfigurationFormValues } from "../types";

const formValues: LlmConfigurationFormValues = {
  name: " Prod OpenAI ",
  provider: "openai_compatible",
  endpoint: "https://api.openai.com/v1/ ",
  apiKeyHeader: " api-key ",
  apiKeyPrefix: "  ",
  apiKey: "   ",
  requiresAuth: true,
  requestTimeoutSeconds: "",
};

describe("LLM configuration normalization", () => {
  it("maps the backend configuration and shows the provider's display name", () => {
    expect(
      normalizeLlmConfigurationSummary({
        id: "c1",
        name: "Local",
        provider: "ollama",
        providerDisplayName: "Ollama",
        baseUrl: "http://localhost:11434",
      }),
    ).toEqual({
      id: "c1",
      provider: "Ollama",
      providerKey: "ollama",
      endpoint: "http://localhost:11434",
      status: null,
      isDefault: false,
    });
  });

  it("rejects payloads without an id", () => {
    expect(() => normalizeLlmConfigurationSummary({ provider: "openai" })).toThrow(
      "Received an invalid LLM configuration from the server.",
    );
  });

  it("shows a placeholder only when a key is stored, and reads the auth mode and timeout", () => {
    const withKey = normalizeLlmConfigurationDetail({
      id: "c1",
      name: "Prod",
      secretConfigured: true,
      authMode: "required",
    });
    expect(withKey).toMatchObject({
      name: "Prod",
      maskedApiKey: STORED_API_KEY_PLACEHOLDER,
      authMode: "required",
    });
    const keyless = normalizeLlmConfigurationDetail({
      id: "c1",
      secretConfigured: false,
      authMode: "optional",
      requestTimeoutSeconds: 120,
    });
    expect(keyless).toMatchObject({
      maskedApiKey: "",
      authMode: "optional",
      requestTimeoutSeconds: 120,
    });
  });

  it("explains a failed connection test by its category, never upstream text", () => {
    expect(normalizeConnectionTestResult({ ok: true, statusClass: "2xx", modelCount: 3 })).toEqual({
      hasPassed: true,
      message: "",
      providerStatusCode: null,
    });
    expect(
      normalizeConnectionTestResult({
        ok: false,
        statusClass: "connection_failed",
        reason: "unreachable",
      }).message,
    ).toMatch(/couldn't be reached/);
    expect(
      normalizeConnectionTestResult({
        ok: false,
        statusClass: "egress_denied",
        reason: "egress_denied:scheme_not_allowed",
      }).message,
    ).toMatch(/EGRESS_MODEL_PRIVATE_ENDPOINTS/);
    expect(normalizeConnectionTestResult({ ok: false, statusClass: "4xx" }).message).toBe(
      "The provider didn't accept the request (4xx).",
    );
  });

  it("sends backend field names, no blank key, and a prefix with its space", () => {
    expect(buildLlmConfigurationPayload(formValues)).toEqual({
      name: "Prod OpenAI",
      baseUrl: "https://api.openai.com/v1",
      apiKeyHeader: "api-key",
      apiKeyPrefix: null,
      requestTimeoutSeconds: null,
    });
    expect(
      buildLlmConfigurationPayload({
        ...formValues,
        apiKeyPrefix: "Bearer",
        apiKey: "sk-12345678",
      }),
    ).toMatchObject({ apiKeyPrefix: "Bearer ", apiKey: "sk-12345678" });
  });

  it("never sends a key when authentication is turned off, and sends the timeout", () => {
    expect(
      buildLlmConfigurationPayload({
        ...formValues,
        provider: "ollama",
        apiKey: "typed-but-switched-off",
        requiresAuth: false,
        requestTimeoutSeconds: "120",
      }),
    ).not.toHaveProperty("apiKey");
    expect(
      buildLlmConfigurationPayload({ ...formValues, requestTimeoutSeconds: "120" })
        .requestTimeoutSeconds,
    ).toBe(120);
  });

  it("reads legacy free-text providers as registry keys", () => {
    expect(toBackendProvider("Claude 3")).toBe("anthropic");
    expect(toBackendProvider("Azure OpenAI")).toBe("azure_openai");
    expect(toBackendProvider("ollama")).toBe("ollama");
    expect(toBackendProvider("vLLM")).toBe("openai_compatible");
  });
});
