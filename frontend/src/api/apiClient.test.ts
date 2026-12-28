import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppError } from "../errors";
import { server } from "../test/server";
import { apiRequest, setUnauthorizedHandler } from "./apiClient";

async function captureError(request: Promise<unknown>): Promise<AppError> {
  try {
    await request;
  } catch (requestError) {
    if (requestError instanceof AppError) return requestError;
  }
  throw new Error("Expected the request to reject with an AppError");
}

describe("apiRequest", () => {
  afterEach(() => setUnauthorizedHandler(null));

  it.each([
    [404, "NOT_FOUND"],
    [500, "SERVER_ERROR"],
  ])("classifies HTTP %i as %s with a friendly message", async (status, expectedCode) => {
    server.use(
      http.get("*/api/probe", () => HttpResponse.json({ message: "stack trace" }, { status })),
    );
    const appError = await captureError(apiRequest("/probe", { retries: 0 }));
    expect(appError.code).toBe(expectedCode);
    expect(appError.message).not.toContain("stack trace");
  });

  it("returns field errors for validation failures", async () => {
    server.use(
      http.post("*/api/probe", () =>
        HttpResponse.json(
          { message: "Fix it.", fieldErrors: { endpoint: "Bad URL" } },
          { status: 422 },
        ),
      ),
    );
    const appError = await captureError(apiRequest("/probe", { method: "POST", body: {} }));
    expect(appError.code).toBe("VALIDATION_ERROR");
    expect(appError.message).toBe("Fix it.");
    expect(appError.fieldErrors).toEqual({ endpoint: "Bad URL" });
  });

  it("reads the backend's problem details: field errors and a user-facing title", async () => {
    server.use(
      http.post("*/api/probe", () =>
        HttpResponse.json(
          { title: "One or more validation errors occurred.", errors: { BaseUrl: ["Required."] } },
          { status: 400 },
        ),
      ),
      http.get("*/api/probe", () =>
        HttpResponse.json(
          { title: "Administrator permission is required.", code: "admin.required" },
          { status: 403 },
        ),
      ),
    );
    const validationError = await captureError(apiRequest("/probe", { method: "POST", body: {} }));
    expect(validationError.message).toBe("One or more validation errors occurred.");
    expect(validationError.fieldErrors).toEqual({ baseUrl: "Required." });

    const permissionError = await captureError(apiRequest("/probe", { retries: 0 }));
    expect(permissionError.code).toBe("FORBIDDEN");
    expect(permissionError.message).toBe("Administrator permission is required.");
  });

  it("invokes the unauthorized handler on 401", async () => {
    const handleUnauthorized = vi.fn();
    setUnauthorizedHandler(handleUnauthorized);
    server.use(http.get("*/api/probe", () => HttpResponse.json({}, { status: 401 })));

    const appError = await captureError(apiRequest("/probe"));
    expect(appError.code).toBe("UNAUTHORIZED");
    expect(handleUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("only treats the backend's own auth failures as an expired session", async () => {
    const handleUnauthorized = vi.fn();
    setUnauthorizedHandler(handleUnauthorized);
    server.use(
      // The backend's auth failure: a Bearer challenge and an `auth.*` problem code.
      http.get("*/api/session-expired", () =>
        HttpResponse.json(
          { title: "Authentication required", status: 401, code: "auth.required" },
          { status: 401, headers: { "WWW-Authenticate": 'Bearer error="invalid_token"' } },
        ),
      ),
      // A provider rejecting a stored API key, passed through by the backend.
      http.get("*/api/provider-rejected", () =>
        HttpResponse.json(
          { title: "Unauthorized", status: 401, detail: "Incorrect API key provided." },
          { status: 401 },
        ),
      ),
      http.get("*/api/provider-raw", () =>
        HttpResponse.json({ error: { message: "invalid x-api-key" } }, { status: 401 }),
      ),
    );

    const providerError = await captureError(apiRequest("/provider-rejected"));
    expect(providerError.code).toBe("UPSTREAM_REJECTED");
    expect(providerError.message).toBe(
      "A connected service rejected the request: Incorrect API key provided.",
    );
    const rawProviderError = await captureError(apiRequest("/provider-raw"));
    expect(rawProviderError.message).toContain("invalid x-api-key");
    expect(handleUnauthorized).not.toHaveBeenCalled();

    const sessionError = await captureError(apiRequest("/session-expired"));
    expect(sessionError.code).toBe("UNAUTHORIZED");
    expect(handleUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("retries idempotent GETs once on server errors but never retries mutations", async () => {
    let getAttempts = 0;
    let postAttempts = 0;
    server.use(
      http.get("*/api/probe", () => {
        getAttempts += 1;
        return getAttempts === 1
          ? HttpResponse.json({}, { status: 503 })
          : HttpResponse.json({ ok: true });
      }),
      http.post("*/api/probe", () => {
        postAttempts += 1;
        return HttpResponse.json({}, { status: 503 });
      }),
    );

    await expect(apiRequest("/probe")).resolves.toEqual({ ok: true });
    expect(getAttempts).toBe(2);

    await captureError(apiRequest("/probe", { method: "POST", body: {} }));
    expect(postAttempts).toBe(1);
  });

  it("sends identical GETs in flight once, but not POSTs or later GETs", async () => {
    const requests: string[] = [];
    server.use(
      http.get("*/api/probe", () => {
        requests.push("GET");
        return HttpResponse.json({ items: [1] });
      }),
      http.post("*/api/probe", () => {
        requests.push("POST");
        return HttpResponse.json({});
      }),
    );

    const [first, second] = await Promise.all([apiRequest("/probe"), apiRequest("/probe")]);
    expect(requests).toEqual(["GET"]);
    expect(second).toEqual(first);
    // Each caller gets its own copy.
    expect(second).not.toBe(first);

    await Promise.all([
      apiRequest("/probe", { method: "POST", body: {} }),
      apiRequest("/probe", { method: "POST", body: {} }),
    ]);
    await apiRequest("/probe");
    expect(requests).toEqual(["GET", "POST", "POST", "GET"]);
  });

  it("returns the body of a successful response as a Blob when asked for one", async () => {
    let accept: string | null = null;
    server.use(
      http.get("*/api/file", ({ request }) => {
        accept = request.headers.get("Accept");
        return new HttpResponse(new Uint8Array([1, 2, 3]));
      }),
    );

    const content = await apiRequest("/file", { responseType: "blob" });

    expect(content).toBeInstanceOf(Blob);
    expect((content as Blob).size).toBe(3);
    expect(accept).toBe("*/*");
  });

  it("still reads an error body as JSON when a Blob was asked for", async () => {
    server.use(
      http.get("*/api/file", () =>
        HttpResponse.json({ title: "Nope", code: "admin.required" }, { status: 403 }),
      ),
    );

    const appError = await captureError(apiRequest("/file", { responseType: "blob" }));
    expect(appError.code).toBe("FORBIDDEN");
  });

  it("classifies network failures", async () => {
    server.use(http.get("*/api/probe", () => HttpResponse.error()));
    const appError = await captureError(apiRequest("/probe", { retries: 0 }));
    expect(appError.code).toBe("NETWORK_ERROR");
  });
});
