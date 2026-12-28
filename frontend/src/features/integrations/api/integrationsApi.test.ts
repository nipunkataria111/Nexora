import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import {
  MOCK_INTEGRATION_DESCRIPTOR,
  mockCatalogTool,
} from "../../../test/mocks/integrationsHandlers";
import { server } from "../../../test/server";
import {
  approveCatalogTool,
  fetchIntegrations,
  normalizeCatalogTool,
  normalizeDescriptor,
  normalizeIntegration,
} from "./integrationsApi";

describe("integration responses", () => {
  it("never reads an unknown state or status as usable", () => {
    expect(normalizeIntegration({ id: "i1", state: "surprise" }).state).toBe("unverified");
    expect(normalizeCatalogTool({ id: "t1", status: "surprise" }).status).toBe("unavailable");
  });

  it("keeps only the state of a credential", () => {
    const integration = normalizeIntegration({
      id: "i1",
      credential: { state: "active", token: "should-never-be-read" },
    });
    expect(integration.credentialState).toBe("active");
    expect(JSON.stringify(integration)).not.toContain("should-never-be-read");
  });

  it("refuses a payload that isn't an integration, tool or description", () => {
    expect(() => normalizeIntegration({})).toThrow("invalid integration");
    expect(() => normalizeCatalogTool(null)).toThrow("invalid integration tool");
    expect(() => normalizeDescriptor({ review: {}, authTypes: [] })).toThrow("invalid");
  });

  it("reads the choices the forms offer", () => {
    const descriptor = normalizeDescriptor(MOCK_INTEGRATION_DESCRIPTOR);
    expect(descriptor.authTypes.map((authType) => authType.type)).toEqual([
      "none",
      "bearer",
      "headers",
      "basic",
      "entra",
    ]);
    expect(descriptor.review.effects).toContain("external");
  });

  it("turns a failed list into an AppError", async () => {
    server.use(
      http.get("*/api/projects/:projectId/integrations", () =>
        HttpResponse.json({ detail: "boom" }, { status: 500 }),
      ),
    );
    await expect(fetchIntegrations("p1")).rejects.toMatchObject({ code: "SERVER_ERROR" });
  });

  it("sends no retries for a tool that isn't safe to repeat", async () => {
    let sentBody: unknown;
    server.use(
      http.post("*/api/projects/p1/integrations/i1/tools/t1/approve", async ({ request }) => {
        sentBody = await request.json();
        return HttpResponse.json(mockCatalogTool({ id: "t1" }));
      }),
    );
    await approveCatalogTool("p1", "i1", "t1", "d1", {
      effect: "read",
      requiresApproval: true,
      isIdempotent: false,
      maxRetries: "3",
      retryBaseDelaySeconds: "2",
      timeoutSeconds: "",
      activate: false,
    });
    expect(sentBody).toEqual({
      definitionId: "d1",
      effect: "read",
      requiresApproval: true,
      isIdempotent: false,
      maxRetries: 0,
      retryBaseDelaySeconds: null,
      timeoutSeconds: null,
    });
  });
});
