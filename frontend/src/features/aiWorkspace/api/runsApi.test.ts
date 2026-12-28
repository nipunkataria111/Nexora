import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { server } from "../../../test/server";
import {
  decideRunApproval,
  downloadRunArtifact,
  fetchRun,
  fetchRunArtifacts,
  fetchRunJournal,
  normalizeJournalEntry,
  fetchRunSummary,
  normalizeRun,
  normalizeRunSummary,
  resumeRun,
  startRun,
} from "./runsApi";

afterEach(() => vi.restoreAllMocks());

describe("run normalization", () => {
  it("maps RunResponse to a snapshot", () => {
    expect(
      normalizeRun({ id: "r1", projectId: "p", status: "Running", currentStep: "draft" }),
    ).toEqual({ id: "r1", status: "Running", currentStep: "draft" });
    expect(normalizeRun({ id: "r1", status: "Pending", currentStep: null }).currentStep).toBeNull();
  });

  it("keeps what the backend says about resuming the run", () => {
    expect(
      normalizeRun({
        id: "r1",
        status: "Failed",
        currentStep: "draft",
        canResume: false,
        resumeReason: "run.configuration_changed",
        failureCode: "provider.http.504",
      }),
    ).toEqual({
      id: "r1",
      status: "Failed",
      currentStep: "draft",
      canResume: false,
      resumeReason: "run.configuration_changed",
      failureCode: "provider.http.504",
    });
  });

  it("leaves `canResume` out unless the backend sent a boolean, so a missing flag is never a yes", () => {
    expect(normalizeRun({ id: "r1", status: "Failed", canResume: "true" })).not.toHaveProperty(
      "canResume",
    );
    expect(normalizeRun({ id: "r1", status: "Failed" })).not.toHaveProperty("canResume");
  });

  it.each([
    null,
    "text",
    [],
    {},
    { id: "r1" },
    { status: "Running" },
    { id: 7, status: "Running" },
  ])("rejects %j, which cannot be followed", (payload) => {
    expect(() => normalizeRun(payload)).toThrow("Received an invalid run from the server.");
  });

  it("keeps a journal entry's data as text, and its timestamp", () => {
    expect(
      normalizeJournalEntry({
        sequence: 4,
        type: "StepCompleted",
        timestamp: "2026-11-10T11:38:18Z",
        data: { state: "{}", count: 3, nested: { a: 1 }, missing: null },
      }),
    ).toEqual({
      sequence: 4,
      type: "StepCompleted",
      timestamp: "2026-11-10T11:38:18Z",
      data: { state: "{}", count: "3", nested: '{"a":1}' },
    });
    expect(normalizeJournalEntry({ sequence: 1, type: "RunStarted", data: null }).data).toEqual({});
  });

  it.each([{ type: "RunStarted" }, { sequence: "1", type: "RunStarted" }, { sequence: 1 }])(
    "rejects the journal entry %j",
    (payload) => {
      expect(() => normalizeJournalEntry(payload)).toThrow(
        "Received an invalid run journal entry from the server.",
      );
    },
  );
});

describe("run requests", () => {
  it("starts a run as JSON in the project, with only the workflow and prompt", async () => {
    const received: { path: string; contentType: string | null; body: unknown }[] = [];
    server.use(
      http.post("*/api/projects/:projectId/runs", async ({ request }) => {
        received.push({
          path: new URL(request.url).pathname,
          contentType: request.headers.get("Content-Type"),
          body: await request.json(),
        });
        return HttpResponse.json({ id: "r1", status: "Pending" }, { status: 202 });
      }),
    );

    const run = await startRun({
      projectId: "project a/b",
      workflowId: "workflow-1",
      instruction: "Do it",
    });

    expect(run).toEqual({ id: "r1", status: "Pending", currentStep: null });
    expect(received).toHaveLength(1);
    const { path, contentType, body } = received[0];
    expect(path).toBe("/api/projects/project%20a%2Fb/runs");
    expect(contentType).toMatch(/^application\/json/);
    expect(body).toEqual({ workflowId: "workflow-1", instruction: "Do it" });
  });

  it("asks for a journal page after a sequence number", async () => {
    let query = "";
    server.use(
      http.get("*/api/projects/p/runs/r/journal", ({ request }) => {
        query = new URL(request.url).search;
        return HttpResponse.json([]);
      }),
    );

    await fetchRunJournal("p", "r", 42, 500);

    expect(query).toBe("?after=42&limit=500");
  });

  it("rejects an artifact list that is not a list", async () => {
    server.use(http.get("*/api/projects/p/runs/r/artifacts", () => HttpResponse.json({})));

    await expect(fetchRunArtifacts("p", "r")).rejects.toThrow(
      "Received an invalid run artifact list from the server.",
    );
  });

  it("reads artifacts, treating a missing size as zero", async () => {
    server.use(
      http.get("*/api/projects/p/runs/r/artifacts", () =>
        HttpResponse.json([{ id: "a1", key: "generated/x.txt" }]),
      ),
    );

    await expect(fetchRunArtifacts("p", "r")).resolves.toEqual([
      { id: "a1", key: "generated/x.txt", contentType: "", sizeBytes: 0, partial: false },
    ]);
  });

  it("reads every field of an ArtifactResponse that the workspace uses", async () => {
    const pptx = "application/vnd.openxmlformats-officedocument.presentationml.presentation";
    server.use(
      http.get("*/api/projects/p/runs/r/artifacts", () =>
        HttpResponse.json([
          {
            id: "a1",
            key: "generated/deck.pptx",
            kind: "File",
            contentType: pptx,
            sizeBytes: 4096,
            sha256: "abc",
            partial: true,
            createdAt: "2026-11-02T10:00:00Z",
          },
        ]),
      ),
    );

    await expect(fetchRunArtifacts("p", "r")).resolves.toEqual([
      { id: "a1", key: "generated/deck.pptx", contentType: pptx, sizeBytes: 4096, partial: true },
    ]);
  });
});

describe("following a run", () => {
  it("reads a run answered with 202 Accepted like any other", async () => {
    server.use(
      http.get("*/api/projects/p/runs/r", () =>
        HttpResponse.json({ id: "r", status: "Running", currentStep: "draft" }, { status: 202 }),
      ),
    );

    await expect(fetchRun("p", "r")).resolves.toEqual({
      id: "r",
      status: "Running",
      currentStep: "draft",
    });
  });

  it("reports an accepted reply without a body as having nothing to report", async () => {
    server.use(http.get("*/api/projects/p/runs/r", () => new HttpResponse(null, { status: 202 })));

    await expect(fetchRun("p", "r")).resolves.toBeNull();
  });

  it("rejects a run whose body is not a run", async () => {
    server.use(http.get("*/api/projects/p/runs/r", () => HttpResponse.json({ status: "Running" })));

    await expect(fetchRun("p", "r")).rejects.toThrow("Received an invalid run from the server.");
  });
});

describe("resuming a run", () => {
  it("posts to the run's resume endpoint, with no body, and returns the run", async () => {
    const received: { method: string; path: string; body: string }[] = [];
    server.use(
      http.post("*/api/projects/:projectId/runs/:runId/resume", async ({ request }) => {
        received.push({
          method: request.method,
          path: new URL(request.url).pathname,
          body: await request.text(),
        });
        return HttpResponse.json({ id: "r 1", status: "Running", currentStep: "review" });
      }),
    );

    await expect(resumeRun("p", "r 1")).resolves.toEqual({
      id: "r 1",
      status: "Running",
      currentStep: "review",
    });
    expect(received).toEqual([
      { method: "POST", path: "/api/projects/p/runs/r%201/resume", body: "" },
    ]);
  });

  it("returns null when the resume is accepted without a body", async () => {
    server.use(
      http.post("*/api/projects/p/runs/r/resume", () => new HttpResponse(null, { status: 202 })),
    );

    await expect(resumeRun("p", "r")).resolves.toBeNull();
  });

  it("is not repeated when it fails in transit", async () => {
    let attempts = 0;
    server.use(
      http.post("*/api/projects/p/runs/r/resume", () => {
        attempts += 1;
        return new HttpResponse(null, { status: 503 });
      }),
    );

    await expect(resumeRun("p", "r")).rejects.toMatchObject({ code: "SERVER_ERROR" });
    expect(attempts).toBe(1);
  });

  it("surfaces a refusal", async () => {
    server.use(
      http.post("*/api/projects/p/runs/r/resume", () =>
        HttpResponse.json(
          { title: "Conflict", detail: "Only an interrupted run can be resumed." },
          { status: 409, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );

    await expect(resumeRun("p", "r")).rejects.toMatchObject({
      code: "VALIDATION_ERROR",
      message: "Only an interrupted run can be resumed.",
    });
  });
});

describe("deciding a tool call", () => {
  function serveDecision(reply: Record<string, unknown>) {
    const bodies: unknown[] = [];
    server.use(
      http.post("*/api/projects/p/runs/r/approvals/a-1", async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json(reply);
      }),
    );
    return bodies;
  }

  it("asks for every later tool call too, and returns what the backend approved", async () => {
    const bodies = serveDecision({ status: "approved", approvedRequestIds: ["a-1", "a-2"] });

    await expect(
      decideRunApproval("p", "r", "a-1", { approved: true, comment: "", approveAllForRun: true }),
    ).resolves.toEqual(["a-1", "a-2"]);
    expect(bodies).toEqual([{ decision: "approve", reason: null, approveAllForRun: true }]);
  });

  it("sends a single decision without it, a rejection never with it", async () => {
    const bodies = serveDecision({ status: "rejected" });

    await expect(
      decideRunApproval("p", "r", "a-1", {
        approved: false,
        comment: "No",
        approveAllForRun: true,
      }),
    ).resolves.toEqual([]);
    expect(bodies).toEqual([{ decision: "reject", reason: "No" }]);
  });
});

describe("downloading an artifact", () => {
  it("fetches the artifact's content as bytes from the run's artifact endpoint", async () => {
    const received: { path: string; accept: string | null }[] = [];
    server.use(
      http.get(
        "*/api/projects/:projectId/runs/:runId/artifacts/:artifactId/content",
        ({ request }) => {
          received.push({
            path: new URL(request.url).pathname,
            accept: request.headers.get("Accept"),
          });
          return new HttpResponse(new Uint8Array([80, 75, 3, 4]), {
            headers: { "Content-Type": "application/octet-stream" },
          });
        },
      ),
    );

    const content = await downloadRunArtifact("p", "r", "a 1");

    expect(received).toEqual([
      { path: "/api/projects/p/runs/r/artifacts/a%201/content", accept: "*/*" },
    ]);
    expect(content).toBeInstanceOf(Blob);
    expect(Array.from(new Uint8Array(await content.arrayBuffer()))).toEqual([80, 75, 3, 4]);
  });

  it("surfaces a missing artifact as a not-found error", async () => {
    server.use(
      http.get(
        "*/api/projects/p/runs/r/artifacts/a1/content",
        () => new HttpResponse(null, { status: 404 }),
      ),
    );

    await expect(downloadRunArtifact("p", "r", "a1")).rejects.toMatchObject({
      code: "NOT_FOUND",
    });
  });
});

describe("run summary", () => {
  it("keeps the text only of a summary that was written", () => {
    expect(
      normalizeRunSummary({ status: "succeeded", summary: "  You compared three suppliers.  " }),
    ).toEqual({
      status: "succeeded",
      text: "You compared three suppliers.",
    });
    expect(normalizeRunSummary({ status: "pending", summary: null })).toEqual({
      status: "pending",
      text: null,
    });
    expect(normalizeRunSummary({ status: "none" })).toEqual({ status: "none", text: null });
  });

  it("never shows an empty summary as a written one", () => {
    expect(normalizeRunSummary({ status: "succeeded", summary: "  " })).toEqual({
      status: "failed",
      text: null,
    });
  });

  it("rejects a reply that is not a summary", () => {
    expect(() => normalizeRunSummary({ status: "done" })).toThrow("invalid run summary");
    expect(() => normalizeRunSummary(null)).toThrow("invalid run summary");
  });

  it("reads the summary of a run in its project", async () => {
    server.use(
      http.get("*/api/projects/p/runs/r/summary", () =>
        HttpResponse.json({ status: "succeeded", summary: "Done." }),
      ),
    );

    await expect(fetchRunSummary("p", "r")).resolves.toEqual({
      status: "succeeded",
      text: "Done.",
    });
  });
});
