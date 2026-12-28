import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { MOCK_RAG_API_KEY } from "../test/mocks/ragHandlers";
import { server } from "../test/server";
import {
  clearRagApiKey,
  getRagApiKey,
  RAG_API_KEY_UNAVAILABLE_MESSAGE,
  readRagApiKey,
} from "./ragApiKey";

const KEY_URL = "*/api/auth/rag-api-key";

/** Counts the key requests. */
function countKeyRequests() {
  const counter = { count: 0 };
  server.events.on("request:start", ({ request }) => {
    if (request.url.endsWith("/auth/rag-api-key")) counter.count += 1;
  });
  return counter;
}

describe("RAG API key", () => {
  it("reads the key from a JSON string or an object holding it", () => {
    expect(readRagApiKey(" key-1 ")).toBe("key-1");
    expect(readRagApiKey({ apiKey: "key-2" })).toBe("key-2");
    expect(readRagApiKey({ key: "key-3" })).toBe("key-3");
    expect(readRagApiKey({ ragApiKey: "key-4" })).toBe("key-4");
    expect(readRagApiKey({ value: "key-5" })).toBe("key-5");
    expect(readRagApiKey({ other: "x" })).toBe("");
    expect(readRagApiKey(null)).toBe("");
  });

  it("fetches the key once and shares it, until it is cleared", async () => {
    const keyRequests = countKeyRequests();

    const [first, second] = await Promise.all([getRagApiKey(), getRagApiKey()]);
    expect(first).toBe(MOCK_RAG_API_KEY);
    expect(second).toBe(MOCK_RAG_API_KEY);
    expect(keyRequests.count).toBe(1);

    clearRagApiKey();
    await getRagApiKey();
    expect(keyRequests.count).toBe(2);
    server.events.removeAllListeners();
  });

  it("doesn't remember a failure", async () => {
    server.use(http.get(KEY_URL, () => HttpResponse.json({}), { once: true }));

    await expect(getRagApiKey()).rejects.toThrow(RAG_API_KEY_UNAVAILABLE_MESSAGE);
    await expect(getRagApiKey()).resolves.toBe(MOCK_RAG_API_KEY);
  });

  it("explains a server failure without the server's wording", async () => {
    server.use(http.get(KEY_URL, () => HttpResponse.json({ title: "Boom" }, { status: 500 })));

    await expect(getRagApiKey()).rejects.toThrow(RAG_API_KEY_UNAVAILABLE_MESSAGE);
  });
});
