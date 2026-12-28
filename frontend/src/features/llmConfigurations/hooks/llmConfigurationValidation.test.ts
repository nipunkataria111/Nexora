import { describe, expect, it } from "vitest";
import type { LlmConfigurationFormValues, LlmProviderDescriptor } from "../types";
import { validateLlmConfigurationForm } from "./llmConfigurationValidation";

const validValues: LlmConfigurationFormValues = {
  name: "OpenAI production",
  provider: "OpenAI",
  apiKeyHeader: "",
  apiKeyPrefix: "",
  endpoint: "https://api.openai.com/v1",
  apiKey: "sk-12345678",
  requiresAuth: true,
  requestTimeoutSeconds: "",
};

const OLLAMA: LlmProviderDescriptor = {
  key: "ollama",
  displayName: "Ollama",
  hosting: "self_hosted",
  auth: "optional",
  defaultBaseUrl: "http://localhost:11434",
  allowHttp: true,
  requiresModelsPath: false,
  generationOptions: ["top_p"],
  requiresContextBudget: true,
};
const ANTHROPIC: LlmProviderDescriptor = {
  ...OLLAMA,
  key: "anthropic",
  displayName: "Anthropic",
  hosting: "cloud",
  auth: "required",
  allowHttp: false,
  requiresContextBudget: false,
};
const ollamaValues = {
  ...validValues,
  provider: "ollama",
  endpoint: "http://localhost:11434",
  apiKey: "",
  requiresAuth: false,
};

describe("validateLlmConfigurationForm", () => {
  it("requires a name and rejects a header with spaces", () => {
    expect(
      validateLlmConfigurationForm(
        { ...validValues, name: " ", apiKeyHeader: "api key" },
        { isApiKeyRequired: true },
      ),
    ).toEqual({
      name: "Enter a name for this configuration.",
      apiKeyHeader: "Header names can't contain spaces.",
    });
  });

  it("accepts a complete form", () => {
    expect(validateLlmConfigurationForm(validValues, { isApiKeyRequired: true })).toEqual({});
  });

  it("requires a provider name", () => {
    expect(
      validateLlmConfigurationForm({ ...validValues, provider: "  " }, { isApiKeyRequired: true })
        .provider,
    ).toBe("Choose the provider.");
  });

  it("requires an https endpoint", () => {
    expect(
      validateLlmConfigurationForm(
        { ...validValues, endpoint: "http://insecure.example.com" },
        { isApiKeyRequired: true },
      ).endpoint,
    ).toBe("Enter a valid https:// URL.");
    expect(
      validateLlmConfigurationForm({ ...validValues, endpoint: " " }, { isApiKeyRequired: true })
        .endpoint,
    ).toBe("Enter the API endpoint.");
  });

  it("requires an API key only when creating, but always enforces minimum length", () => {
    const withoutKey = { ...validValues, apiKey: "" };
    expect(validateLlmConfigurationForm(withoutKey, { isApiKeyRequired: true }).apiKey).toBe(
      "Enter the API key.",
    );
    expect(validateLlmConfigurationForm(withoutKey, { isApiKeyRequired: false })).toEqual({});
    expect(
      validateLlmConfigurationForm({ ...validValues, apiKey: "short" }, { isApiKeyRequired: false })
        .apiKey,
    ).toBe("API keys are at least 8 characters.");
  });

  it("lets Ollama connect without a key over http, and asks for one only when authentication is on", () => {
    expect(
      validateLlmConfigurationForm(ollamaValues, { isApiKeyRequired: true, provider: OLLAMA }),
    ).toEqual({});
    expect(
      validateLlmConfigurationForm(
        { ...ollamaValues, requiresAuth: true },
        { isApiKeyRequired: true, provider: OLLAMA },
      ).apiKey,
    ).toBe("Enter the API key.");
    expect(
      validateLlmConfigurationForm(
        { ...ollamaValues, endpoint: "ftp://localhost:11434" },
        { isApiKeyRequired: true, provider: OLLAMA },
      ).endpoint,
    ).toBe("Enter a valid http:// or https:// URL.");
  });

  it("keeps https and a key mandatory for cloud providers", () => {
    const errors = validateLlmConfigurationForm(
      { ...validValues, provider: "anthropic", endpoint: "http://api.anthropic.com", apiKey: "" },
      { isApiKeyRequired: true, provider: ANTHROPIC },
    );
    expect(errors.endpoint).toBe("Enter a valid https:// URL.");
    expect(errors.apiKey).toBe("Enter the API key.");
  });

  it("checks the optional request timeout", () => {
    for (const bad of ["0", "1.5", "abc", "4000"]) {
      expect(
        validateLlmConfigurationForm(
          { ...ollamaValues, requestTimeoutSeconds: bad },
          { isApiKeyRequired: true, provider: OLLAMA },
        ).requestTimeoutSeconds,
      ).toBeDefined();
    }
    expect(
      validateLlmConfigurationForm(
        { ...ollamaValues, requestTimeoutSeconds: "120" },
        { isApiKeyRequired: true, provider: OLLAMA },
      ),
    ).toEqual({});
  });
});
