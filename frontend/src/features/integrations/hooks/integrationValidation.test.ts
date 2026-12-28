import { describe, expect, it } from "vitest";
import { MOCK_INTEGRATION_DESCRIPTOR } from "../../../test/mocks/integrationsHandlers";
import { normalizeDescriptor } from "../api/integrationsApi";
import type { HeaderEntry, IntegrationFormValues, ReviewFormValues } from "../types";
import {
  claimsDestructive,
  isApprovalForced,
  offeredEffects,
  readCredential,
  validateIntegrationForm,
  validateReview,
} from "./integrationValidation";

const descriptor = normalizeDescriptor(MOCK_INTEGRATION_DESCRIPTOR);
const [, bearer, headers, basic] = descriptor.authTypes;

const form = (changes: Partial<IntegrationFormValues> = {}): IntegrationFormValues => ({
  name: "Tracker",
  url: "https://tracker.example.com/mcp",
  alias: "",
  authType: "none",
  oauthScopes: "",
  timeoutSeconds: "",
  enabled: true,
  ...changes,
});

const review = (changes: Partial<ReviewFormValues> = {}): ReviewFormValues => ({
  effect: "read",
  requiresApproval: true,
  isIdempotent: false,
  maxRetries: "0",
  retryBaseDelaySeconds: "",
  timeoutSeconds: "",
  activate: false,
  ...changes,
});

const row = (name: string, value: string): HeaderEntry => ({ rowId: name || value, name, value });

describe("integration form checks", () => {
  it("accepts a complete form", () => {
    expect(validateIntegrationForm(form(), descriptor)).toEqual({});
  });

  it("names every problem", () => {
    const errors = validateIntegrationForm(
      form({ name: " ", url: "tracker", alias: "Not Allowed", timeoutSeconds: "31" }),
      descriptor,
    );
    expect(Object.keys(errors).sort()).toEqual(["alias", "name", "timeoutSeconds", "url"]);
  });
});

describe("Microsoft sign-in checks", () => {
  it("needs scopes only for a Microsoft sign-in", () => {
    expect(validateIntegrationForm(form({ authType: "entra" }), descriptor)).toHaveProperty(
      "oauthScopes",
    );
    expect(
      validateIntegrationForm(
        form({ authType: "entra", oauthScopes: "https://mcp.dev.azure.com/.default" }),
        descriptor,
      ),
    ).toEqual({});
    expect(validateIntegrationForm(form({ authType: "bearer" }), descriptor)).toEqual({});
  });

  it("never reads a typed value for a Microsoft sign-in", () => {
    const entra = descriptor.authTypes.find((authType) => authType.type === "entra")!;
    expect(readCredential(entra, { token: "x" }, [])).toHaveProperty("error");
  });
});

describe("credential checks", () => {
  it("reads a user name and a token for basic authentication", () => {
    expect(readCredential(basic, { username: " jane@example.com ", token: " tok-1 " }, [])).toEqual(
      {
        credential: { username: "jane@example.com", token: "tok-1" },
      },
    );
    expect(readCredential(basic, { token: "tok-1" }, [])).toEqual({
      error: "Enter the e-mail or user name.",
    });
    expect(readCredential(basic, { username: "jane@example.com" }, [])).toEqual({
      error: "Enter the API token.",
    });
  });

  it("reads a token and headers", () => {
    expect(readCredential(bearer, { token: " abc " }, [])).toEqual({
      credential: { token: "abc" },
    });
    expect(readCredential(headers, {}, [row("X-Key", "v"), row("", "")])).toEqual({
      credential: { headers: { "X-Key": "v" } },
    });
  });

  it("says what is missing", () => {
    expect(readCredential(bearer, {}, [])).toEqual({ error: "Enter the token." });
    expect(readCredential(headers, {}, [row("", "")])).toEqual({
      error: "Add at least one header.",
    });
    expect(readCredential(headers, {}, [row("X-Key", "")])).toHaveProperty("error");
    expect(readCredential(headers, {}, [row("a", "1"), row("A", "2")])).toHaveProperty("error");
  });
});

describe("review checks", () => {
  const destructive = {
    id: "d",
    version: 1,
    description: "",
    inputSchema: {},
    outputSchema: null,
    annotations: { destructiveHint: true },
    reviewState: "pending",
  };

  it("lets a server's claim only tighten the policy", () => {
    expect(claimsDestructive(destructive)).toBe(true);
    expect(claimsDestructive({ ...destructive, annotations: { readOnlyHint: true } })).toBe(false);
    expect(offeredEffects(descriptor.review, true)).toEqual(["destructive", "external"]);
    expect(isApprovalForced(descriptor.review, "read", false)).toBe(false);
    expect(isApprovalForced(descriptor.review, "external", false)).toBe(true);
    expect(isApprovalForced(descriptor.review, "read", true)).toBe(true);
  });

  it("needs an effect, and a delay for retries", () => {
    expect(validateReview(review({ effect: "" }), descriptor.review, 30, false)).toHaveProperty(
      "effect",
    );
    const retrying = review({ isIdempotent: true, maxRetries: "2" });
    expect(validateReview(retrying, descriptor.review, 30, false)).toHaveProperty(
      "retryBaseDelaySeconds",
    );
    expect(
      validateReview({ ...retrying, retryBaseDelaySeconds: "1" }, descriptor.review, 30, false),
    ).toEqual({});
    expect(
      validateReview(review({ isIdempotent: true, maxRetries: "9" }), descriptor.review, 30, false),
    ).toHaveProperty("maxRetries");
  });
});
