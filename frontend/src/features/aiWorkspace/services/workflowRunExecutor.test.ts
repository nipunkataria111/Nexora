import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { server } from "../../../test/server";
import { describeAccountFailure } from "./accountRuns";
import {
  ARTIFACTS_UNAVAILABLE_NOTE,
  executeWorkflowRun,
  GENERATED_FILES_MESSAGE,
  NO_OUTPUT_MESSAGE,
  NOT_CANCELLED_NOTE,
  resumeWorkflowRun,
} from "./workflowRunExecutor";

const REQUEST = { projectId: "project-1", workflowId: "workflow-1", instruction: "Summarise it" };
const RUN_ID = "11111111-1111-4111-8111-111111111111";
const RUN = { projectId: REQUEST.projectId, runId: RUN_ID };
const RUNS = `*/api/projects/${REQUEST.projectId}/runs`;

const noWait = () => Promise.resolve();
const signal = () => new AbortController().signal;

/** `extra` is what the backend adds to a stopped run: `canResume`, `resumeReason`, `failureCode`. */
function runBody(
  status: string,
  currentStep: string | null = null,
  extra: Record<string, unknown> = {},
) {
  return {
    id: RUN_ID,
    projectId: REQUEST.projectId,
    workflowId: REQUEST.workflowId,
    status,
    currentStep,
    ...extra,
  };
}

function stepCompleted(sequence: number, state: Record<string, unknown>) {
  return { sequence, type: "StepCompleted", data: { stepId: "s", state: JSON.stringify(state) } };
}

function artifact(id: string, key: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    key,
    kind: "File",
    contentType: "text/plain",
    sizeBytes: 10,
    partial: false,
    ...extra,
  };
}

/** Serves a run that reports `statuses` in order (the last repeats), with the given journal. */
function serveRun({
  statuses,
  currentStep = null,
  journal = [],
  artifacts = [],
  runExtra = {},
}: {
  statuses: string[];
  currentStep?: string | null;
  journal?: unknown[];
  artifacts?: unknown[];
  runExtra?: Record<string, unknown>;
}) {
  const startedRequests: { workflowId: string; instruction: string }[] = [];
  const journalReads: string[] = [];
  let reads = 0;
  server.use(
    http.post(RUNS, async ({ request }) => {
      startedRequests.push((await request.json()) as { workflowId: string; instruction: string });
      return HttpResponse.json(runBody(statuses[0], currentStep, runExtra), { status: 202 });
    }),
    http.get(`${RUNS}/${RUN_ID}`, () => {
      reads += 1;
      return HttpResponse.json(
        runBody(statuses[Math.min(reads, statuses.length - 1)], currentStep, runExtra),
      );
    }),
    http.get(`${RUNS}/${RUN_ID}/journal`, ({ request }) => {
      journalReads.push(new URL(request.url).search);
      return HttpResponse.json(journal);
    }),
    http.get(`${RUNS}/${RUN_ID}/artifacts`, () => HttpResponse.json(artifacts)),
  );
  return { startedRequests, journalReads, getReads: () => reads };
}

afterEach(() => vi.restoreAllMocks());

describe("executeWorkflowRun", () => {
  it("starts the selected project's workflow with the prompt, then waits for it to finish", async () => {
    const { startedRequests, getReads } = serveRun({
      statuses: ["Pending", "Running", "Completed"],
      journal: [stepCompleted(2, { answer: "The summary." })],
    });
    const sleep = vi.fn<(delayMs: number, signal: AbortSignal) => Promise<void>>(noWait);

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep, pollIntervalMs: 50 });

    expect(outcome).toEqual({ kind: "result", run: RUN, text: "The summary.", artifacts: [] });
    expect(startedRequests).toEqual([{ workflowId: "workflow-1", instruction: "Summarise it" }]);
    expect(getReads()).toBe(2);
    expect(sleep).toHaveBeenCalledTimes(2);
    expect(sleep).toHaveBeenCalledWith(50, expect.any(AbortSignal));
  });

  it("does not poll a run that has already finished", async () => {
    const { getReads } = serveRun({
      statuses: ["Completed"],
      journal: [stepCompleted(1, { answer: "Done." })],
    });
    const sleep = vi.fn<(delayMs: number, signal: AbortSignal) => Promise<void>>(noWait);

    await executeWorkflowRun(REQUEST, signal(), { sleep });

    expect(getReads()).toBe(0);
    expect(sleep).not.toHaveBeenCalled();
  });

  it.each(["COMPLETED", "completed", "Succeeded"])(
    "treats the status %s as a finished run",
    async (status) => {
      serveRun({ statuses: ["running", status], journal: [stepCompleted(1, { a: "x" })] });

      await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toEqual({
        kind: "result",
        run: RUN,
        text: "x",
        artifacts: [],
      });
    },
  );

  it("takes the result from what the last agent wrote, not earlier steps' variables", async () => {
    serveRun({
      statuses: ["Completed"],
      journal: [
        stepCompleted(2, { draft: "First pass" }),
        { sequence: 3, type: "StepStarted", data: { stepId: "t" } },
        stepCompleted(4, { draft: "First pass", final: "Final answer" }),
        // A terminal step that writes nothing new doesn't replace the answer.
        stepCompleted(5, { draft: "First pass", final: "Final answer" }),
        { sequence: 6, type: "RunCompleted", data: {} },
      ],
    });

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep: noWait });

    expect(outcome).toMatchObject({ kind: "result", text: "Final answer" });
  });

  it("shows each variable by name when the last step wrote several", async () => {
    serveRun({
      statuses: ["Completed"],
      journal: [
        stepCompleted(1, { draft: "First pass" }),
        stepCompleted(2, { draft: "First pass", a: "From A", b: "From B" }),
      ],
    });

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep: noWait });

    expect(outcome).toMatchObject({ kind: "result", text: "a\nFrom A\n\nb\nFrom B" });
  });

  it("returns the files the run generated, not the documents that were sent in", async () => {
    const pptx = "application/vnd.openxmlformats-officedocument.presentationml.presentation";
    serveRun({
      statuses: ["Completed"],
      journal: [stepCompleted(1, { summary: "Slides attached." })],
      artifacts: [
        artifact("a1", "uploads/000-brief.txt"),
        artifact("a2", "generated/overview.pptx", { contentType: pptx, sizeBytes: 2048 }),
      ],
    });

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep: noWait });

    expect(outcome).toEqual({
      kind: "result",
      run: RUN,
      text: "Slides attached.",
      artifacts: [
        {
          id: "a2",
          key: "generated/overview.pptx",
          contentType: pptx,
          sizeBytes: 2048,
          partial: false,
        },
      ],
    });
  });

  it("says files were generated when they are the only output", async () => {
    serveRun({
      statuses: ["Completed"],
      journal: [{ sequence: 1, type: "RunCompleted", data: {} }],
      artifacts: [artifact("a2", "generated/overview.pptx")],
    });

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toMatchObject({
      kind: "result",
      text: GENERATED_FILES_MESSAGE,
    });
  });

  it("says so when a finished run produced nothing", async () => {
    serveRun({
      statuses: ["Completed"],
      journal: [{ sequence: 1, type: "RunCompleted", data: {} }],
    });

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toEqual({
      kind: "result",
      run: RUN,
      text: NO_OUTPUT_MESSAGE,
      artifacts: [],
    });
  });

  it("still shows the result when the list of generated files cannot be read", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveRun({ statuses: ["Completed"], journal: [stepCompleted(1, { answer: "Done." })] });
    server.use(
      http.get(`${RUNS}/${RUN_ID}/artifacts`, () => new HttpResponse(null, { status: 500 })),
    );

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toMatchObject({
      kind: "result",
      text: `Done.\n\n${ARTIFACTS_UNAVAILABLE_NOTE}`,
      artifacts: [],
    });
  });

  it("reads a journal longer than one page, even when the server returns shorter pages than asked", async () => {
    const requestedAfter: string[] = [];
    server.use(
      http.post(RUNS, () => HttpResponse.json(runBody("Completed"), { status: 202 })),
      http.get(`${RUNS}/${RUN_ID}/artifacts`, () => HttpResponse.json([])),
      http.get(`${RUNS}/${RUN_ID}/journal`, ({ request }) => {
        const after = Number(new URL(request.url).searchParams.get("after"));
        requestedAfter.push(String(after));
        if (after === 0) {
          return HttpResponse.json([
            { sequence: 1, type: "StepStarted", data: {} },
            { sequence: 2, type: "StepStarted", data: {} },
          ]);
        }
        if (after === 2) return HttpResponse.json([stepCompleted(3, { answer: "From page two" })]);
        return HttpResponse.json([]);
      }),
    );

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep: noWait });

    expect(requestedAfter).toEqual(["0", "2", "3"]);
    expect(outcome).toMatchObject({ kind: "result", text: "From page two" });
  });

  it("stops reading a journal whose pages do not advance", async () => {
    serveRun({ statuses: ["Completed"], journal: [stepCompleted(1, { answer: "Once." })] });

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep: noWait });

    expect(outcome).toMatchObject({ kind: "result", text: "Once." });
  });
});

describe("executeWorkflowRun: runs that stop early", () => {
  it("reports a failed run with the backend's failure code and step, and allows a retry", async () => {
    const { journalReads } = serveRun({
      statuses: ["Failed"],
      currentStep: "draft",
      journal: [{ sequence: 2, type: "RunFailed", data: { code: "step.unhandled" } }],
    });

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep: noWait });

    expect(outcome).toEqual({
      kind: "stopped",
      run: RUN,
      message: 'The workflow failed (step.unhandled) at step "draft".',
      canRetry: true,
      canResume: false,
      artifacts: [],
    });
    expect(journalReads[0]).toContain("after=0");
    expect(journalReads[0]).toContain("limit=");
  });

  it.each([
    ["provider.http.504", "timed out"],
    ["provider.http.503", "was unavailable"],
    ["provider.http.502", "returned an error"],
  ])(
    "offers to resume a run a provider error (%s) stopped, naming the step, next to a retry",
    async (code, wording) => {
      serveRun({
        statuses: ["Failed"],
        currentStep: "step-challenge",
        runExtra: { canResume: true, failureCode: code },
        journal: [
          { sequence: 7, type: "StepFailed", data: { stepId: "step-challenge", code } },
          { sequence: 8, type: "RunFailed", data: { code } },
        ],
      });

      const outcome = await executeWorkflowRun(REQUEST, signal(), {
        sleep: noWait,
        stepName: (stepId) => (stepId === "step-challenge" ? "Challenger" : stepId),
      });

      expect(outcome).toMatchObject({
        kind: "stopped",
        message: `The model provider ${wording} during Challenger. Your completed work is saved. Resume to retry Challenger from where it stopped, or try again to start over.`,
        canRetry: true,
        canResume: true,
      });
    },
  );

  it("tells the starter to connect their account when a run stopped for want of it", async () => {
    const code = "tool.denied.credential_unavailable";
    const failed = runBody("failed", "draft");
    server.use(
      http.post(RUNS, () => HttpResponse.json(failed, { status: 202 })),
      http.get(`${RUNS}/${RUN_ID}`, () => HttpResponse.json(failed)),
      http.get(`${RUNS}/${RUN_ID}/events`, ({ request }) => {
        const isFirstPage = new URL(request.url).searchParams.get("afterSeq") === "0";
        return HttpResponse.json({
          items: isFirstPage ? [{ seq: 1, type: "run.failed", data: { code } }] : [],
        });
      }),
    );

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toMatchObject({
      kind: "stopped",
      message: `The workflow failed (${code}) at step "draft". ${describeAccountFailure(code)}`,
    });
  });

  it("offers to resume any failed run the backend says can be resumed, whatever the failure was", async () => {
    serveRun({
      statuses: ["Failed"],
      currentStep: "draft",
      runExtra: { canResume: true },
      journal: [{ sequence: 2, type: "RunFailed", data: { code: "agent.timeout" } }],
    });

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toMatchObject({
      kind: "stopped",
      message:
        'The workflow failed (agent.timeout) at step "draft". Your completed work is saved. Resume to continue from where it stopped, or try again to start over.',
      canRetry: true,
      canResume: true,
    });
  });

  it("doesn't offer to resume a provider failure the backend says can't be resumed, and says why", async () => {
    serveRun({
      statuses: ["Failed"],
      currentStep: "step-challenge",
      runExtra: { canResume: false, resumeReason: "run.configuration_changed" },
      journal: [{ sequence: 2, type: "StepFailed", data: { code: "provider.http.504" } }],
    });

    await expect(
      executeWorkflowRun(REQUEST, signal(), { sleep: noWait, stepName: () => "Challenger" }),
    ).resolves.toMatchObject({
      message:
        "The workflow failed (provider.http.504) at step \"Challenger\". It can't be resumed: The project's configuration changed after this run started.",
      canRetry: true,
      canResume: false,
    });
  });

  it("explains a reason code it has no wording for in general terms, never as the raw code", async () => {
    serveRun({
      statuses: ["Failed"],
      runExtra: { canResume: false, resumeReason: "run.something_new" },
      journal: [{ sequence: 2, type: "RunFailed", data: { code: "step.unhandled" } }],
    });

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep: noWait });

    expect(outcome).toMatchObject({
      message:
        "The workflow failed (step.unhandled). It can't be resumed: The platform doesn't allow this run to be resumed.",
      canResume: false,
    });
    expect(outcome.kind === "stopped" && outcome.message).not.toContain("run.something_new");
  });

  it("doesn't offer to resume a run the backend didn't say could be resumed", async () => {
    serveRun({
      statuses: ["Failed"],
      currentStep: "step-challenge",
      journal: [{ sequence: 2, type: "StepFailed", data: { code: "provider.http.504" } }],
    });

    await expect(
      executeWorkflowRun(REQUEST, signal(), {
        sleep: noWait,
        stepName: () => "Challenger",
      }),
    ).resolves.toMatchObject({
      message: 'The workflow failed (provider.http.504) at step "Challenger".',
      canRetry: true,
      canResume: false,
    });
  });

  it("doesn't offer to resume a cancelled run, even if the backend's flag were set", async () => {
    serveRun({ statuses: ["Cancelled"], runExtra: { canResume: true } });

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toMatchObject({
      canRetry: true,
      canResume: false,
    });
  });

  it("still reports a failed run when its journal cannot be read", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveRun({ statuses: ["Failed"] });
    server.use(
      http.get(`${RUNS}/${RUN_ID}/journal`, () => new HttpResponse(null, { status: 500 })),
    );

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toMatchObject({
      kind: "stopped",
      message: "The workflow failed.",
      canRetry: true,
    });
  });

  it("shows what a failed run produced before it stopped, with its partial files", async () => {
    serveRun({
      statuses: ["Failed"],
      journal: [
        stepCompleted(2, { outline: "Three sections" }),
        { sequence: 3, type: "RunFailed", data: { code: "agent.timeout" } },
      ],
      artifacts: [artifact("a3", "generated/outline.pptx", { partial: true })],
    });

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep: noWait });

    expect(outcome).toMatchObject({
      kind: "stopped",
      message: "The workflow failed (agent.timeout).\n\nOutput so far:\nThree sections",
      artifacts: [{ id: "a3", key: "generated/outline.pptx", partial: true }],
    });
  });

  it("reports an interrupted run from its journal and offers to resume it, not to start another", async () => {
    const { journalReads } = serveRun({
      statuses: ["Running", "Interrupted"],
      currentStep: "review",
      runExtra: { canResume: true },
      journal: [stepCompleted(2, { draft: "Half done" })],
    });

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep: noWait });

    expect(outcome).toEqual({
      kind: "stopped",
      run: RUN,
      message:
        'The workflow was interrupted at step "review". Resume it to continue from where it stopped.\n\nOutput so far:\nHalf done',
      canRetry: false,
      canResume: true,
      artifacts: [],
    });
    expect(journalReads).toHaveLength(2);
  });

  it("allows only a retry for an interrupted run the backend won't resume", async () => {
    serveRun({
      statuses: ["Interrupted"],
      currentStep: "review",
      runExtra: { canResume: false, resumeReason: "run.side_effect_indeterminate" },
    });

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toMatchObject({
      message:
        'The workflow was interrupted at step "review". It can\'t be resumed: The step that stopped had already used a tool, so running it again could repeat what it did.',
      canRetry: true,
      canResume: false,
    });
  });

  it("treats a cancelled run as finished and allows a retry", async () => {
    serveRun({ statuses: ["Cancelled"] });

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toEqual({
      kind: "stopped",
      run: RUN,
      message: "The workflow was cancelled before it finished.",
      canRetry: true,
      canResume: false,
      artifacts: [],
    });
  });

  it("keeps following a run that waits for an approval until it ends", async () => {
    serveRun({
      statuses: ["Running", "AwaitingApproval", "AwaitingApproval", "Running", "Completed"],
      journal: [stepCompleted(1, { answer: "Approved and done." })],
    });

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toMatchObject({
      kind: "result",
      text: "Approved and done.",
    });
  });
});

describe("executeWorkflowRun: waiting", () => {
  it("keeps polling a long-running workflow until the backend reports a terminal status", async () => {
    const { getReads } = serveRun({
      statuses: [...Array.from({ length: 400 }, () => "Running"), "Completed"],
      journal: [stepCompleted(1, { answer: "Finally." })],
    });
    const sleep = vi.fn<(delayMs: number, signal: AbortSignal) => Promise<void>>(noWait);

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep, pollIntervalMs: 1_000 });

    expect(outcome).toMatchObject({ kind: "result", text: "Finally." });
    expect(getReads()).toBe(400);
    // Every delay between polls is the plain interval: no deadline shortens the wait.
    expect(new Set(sleep.mock.calls.map(([delay]) => delay))).toEqual(new Set([1_000]));
  });

  it("never has two requests for the run in flight at once", async () => {
    let inFlight = 0;
    let mostInFlight = 0;
    let reads = 0;
    server.use(
      http.post(RUNS, () => HttpResponse.json(runBody("Running"), { status: 202 })),
      http.get(`${RUNS}/${RUN_ID}`, async () => {
        inFlight += 1;
        mostInFlight = Math.max(mostInFlight, inFlight);
        reads += 1;
        await new Promise((resolve) => setTimeout(resolve, 5));
        inFlight -= 1;
        return HttpResponse.json(runBody(reads < 5 ? "Running" : "Completed"));
      }),
      http.get(`${RUNS}/${RUN_ID}/journal`, () => HttpResponse.json([])),
      http.get(`${RUNS}/${RUN_ID}/artifacts`, () => HttpResponse.json([])),
    );

    await executeWorkflowRun(REQUEST, signal(), { sleep: noWait });

    expect(reads).toBe(5);
    expect(mostInFlight).toBe(1);
  });

  it("keeps waiting through a network outage, backing off up to a ceiling", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveRun({ statuses: ["Running"], journal: [stepCompleted(1, { answer: "Recovered." })] });
    // The API client tries each poll twice, so six failed requests are three failed polls.
    let failuresLeft = 6;
    server.use(
      http.get(`${RUNS}/${RUN_ID}`, () => {
        if (failuresLeft > 0) {
          failuresLeft -= 1;
          return HttpResponse.error();
        }
        return HttpResponse.json(runBody("Completed"));
      }),
    );
    const sleep = vi.fn<(delayMs: number, signal: AbortSignal) => Promise<void>>(noWait);

    const outcome = await executeWorkflowRun(REQUEST, signal(), {
      sleep,
      pollIntervalMs: 50,
      maxBackoffMs: 150,
    });

    expect(outcome).toMatchObject({ kind: "result", text: "Recovered." });
    expect(sleep.mock.calls.map(([delay]) => delay)).toEqual([50, 100, 150, 150]);
  });

  it("keeps waiting through server errors while polling", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveRun({ statuses: ["Running"], journal: [stepCompleted(1, { answer: "Done." })] });
    let failuresLeft = 2;
    server.use(
      http.get(`${RUNS}/${RUN_ID}`, () => {
        if (failuresLeft > 0) {
          failuresLeft -= 1;
          return new HttpResponse(null, { status: 503 });
        }
        return HttpResponse.json(runBody("Completed"));
      }),
    );

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toMatchObject({
      kind: "result",
      text: "Done.",
    });
  });

  it("keeps waiting when the server accepts a poll without a body", async () => {
    serveRun({ statuses: ["Running"], journal: [stepCompleted(1, { answer: "Done." })] });
    let reads = 0;
    server.use(
      http.get(`${RUNS}/${RUN_ID}`, () => {
        reads += 1;
        return reads < 3
          ? new HttpResponse(null, { status: 202 })
          : HttpResponse.json(runBody("Completed"));
      }),
    );

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).resolves.toMatchObject({
      kind: "result",
      text: "Done.",
    });
    expect(reads).toBe(3);
  });

  it("ends a wait that can no longer succeed, without offering a second run", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveRun({ statuses: ["Running"] });
    server.use(http.get(`${RUNS}/${RUN_ID}`, () => HttpResponse.json({}, { status: 404 })));

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep: noWait });

    expect(outcome).toMatchObject({ kind: "stopped", canRetry: false, canResume: false });
    expect(outcome.kind === "stopped" && outcome.message).toContain(NOT_CANCELLED_NOTE);
  });

  it("ends the wait, not the app, when the backend reports a status it does not know", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveRun({ statuses: ["Teleporting"] });

    const outcome = await executeWorkflowRun(REQUEST, signal(), { sleep: noWait });

    expect(outcome).toMatchObject({ kind: "stopped", canRetry: false });
    expect(outcome.kind === "stopped" && outcome.message).toContain(
      'unknown run status "Teleporting"',
    );
  });

  it("stops waiting as soon as it is aborted between polls", async () => {
    const { getReads } = serveRun({ statuses: ["Running"] });
    const controller = new AbortController();
    const pendingOutcome = executeWorkflowRun(REQUEST, controller.signal, {
      pollIntervalMs: 60_000,
    });

    // Let the run start so the executor is waiting between polls.
    await new Promise((resolve) => setTimeout(resolve, 100));
    controller.abort(new Error("superseded"));

    await expect(pendingOutcome).rejects.toThrow("superseded");
    expect(getReads()).toBe(0);
  });

  it("cancels the poll request that is in flight and does not poll again", async () => {
    let reads = 0;
    server.use(
      http.post(RUNS, () => HttpResponse.json(runBody("Running"), { status: 202 })),
      http.get(`${RUNS}/${RUN_ID}`, async () => {
        reads += 1;
        await new Promise((resolve) => setTimeout(resolve, 300));
        return HttpResponse.json(runBody("Running"));
      }),
    );
    const controller = new AbortController();
    const pendingOutcome = executeWorkflowRun(REQUEST, controller.signal, { sleep: noWait });

    await new Promise((resolve) => setTimeout(resolve, 100));
    controller.abort(new Error("new chat"));

    await expect(pendingOutcome).rejects.toThrow();
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(reads).toBe(1);
  });
});

describe("executeWorkflowRun: contract failures", () => {
  it("rejects a start response without a run id", async () => {
    server.use(http.post(RUNS, () => HttpResponse.json({ status: "Pending" }, { status: 202 })));

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).rejects.toThrow(
      "Received an invalid run from the server.",
    );
  });

  it("rejects a result whose variables are not valid JSON", async () => {
    serveRun({
      statuses: ["Completed"],
      journal: [{ sequence: 1, type: "StepCompleted", data: { state: "{not json" } }],
    });

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).rejects.toThrow(
      "Received an invalid run result from the server.",
    );
  });

  it("rejects a journal that is not a list", async () => {
    serveRun({ statuses: ["Completed"], journal: [] });
    server.use(http.get(`${RUNS}/${RUN_ID}/journal`, () => HttpResponse.json({ items: [] })));

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).rejects.toThrow(
      "Received an invalid run journal from the server.",
    );
  });

  it("surfaces the backend's refusal to start a run", async () => {
    server.use(
      http.post(RUNS, () =>
        HttpResponse.json(
          {
            title: "Forbidden",
            detail: "You are not assigned to this project.",
            code: "project.not_assigned",
          },
          { status: 403, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );

    await expect(executeWorkflowRun(REQUEST, signal(), { sleep: noWait })).rejects.toMatchObject({
      code: "FORBIDDEN",
      message: "You are not assigned to this project.",
    });
  });
});

describe("resumeWorkflowRun", () => {
  function serveResume(
    resumeResponse: () => Response,
    statusesAfter: string[],
    journal: unknown[],
    runExtra: Record<string, unknown> = {},
  ) {
    let resumes = 0;
    let starts = 0;
    let reads = 0;
    server.use(
      http.post(RUNS, () => {
        starts += 1;
        return HttpResponse.json(runBody("Pending"), { status: 202 });
      }),
      http.post(`${RUNS}/${RUN_ID}/resume`, () => {
        resumes += 1;
        return resumeResponse();
      }),
      http.get(`${RUNS}/${RUN_ID}`, () => {
        reads += 1;
        return HttpResponse.json(
          runBody(statusesAfter[Math.min(reads - 1, statusesAfter.length - 1)], null, runExtra),
        );
      }),
      http.get(`${RUNS}/${RUN_ID}/journal`, () => HttpResponse.json(journal)),
      http.get(`${RUNS}/${RUN_ID}/artifacts`, () => HttpResponse.json([])),
    );
    return { counts: () => ({ resumes, starts, reads }) };
  }

  it("resumes the same run, polls it to the end and returns its result without starting a new run", async () => {
    const { counts } = serveResume(
      () => HttpResponse.json(runBody("Running")),
      ["Running", "Completed"],
      [stepCompleted(4, { answer: "Resumed and done." })],
    );

    const outcome = await resumeWorkflowRun(RUN, signal(), { sleep: noWait });

    expect(outcome).toEqual({
      kind: "result",
      run: RUN,
      text: "Resumed and done.",
      artifacts: [],
    });
    expect(counts()).toEqual({ resumes: 1, starts: 0, reads: 2 });
  });

  it("can be interrupted again, and then offers to resume again", async () => {
    serveResume(() => HttpResponse.json(runBody("Running")), ["Interrupted"], [], {
      canResume: true,
    });

    await expect(resumeWorkflowRun(RUN, signal(), { sleep: noWait })).resolves.toMatchObject({
      kind: "stopped",
      canResume: true,
      canRetry: false,
    });
  });

  it("waits before its first poll when the server accepts the resume without describing the run", async () => {
    const { counts } = serveResume(
      () => new HttpResponse(null, { status: 202 }),
      ["Completed"],
      [stepCompleted(4, { answer: "Done." })],
    );
    const sleep = vi.fn<(delayMs: number, signal: AbortSignal) => Promise<void>>(noWait);

    const outcome = await resumeWorkflowRun(RUN, signal(), { sleep, pollIntervalMs: 50 });

    expect(outcome).toMatchObject({ kind: "result", text: "Done." });
    expect(sleep).toHaveBeenCalledWith(50, expect.any(AbortSignal));
    expect(counts().reads).toBe(1);
  });

  it("throws when the resume is refused and does not poll", async () => {
    const { counts } = serveResume(
      () =>
        HttpResponse.json(
          { title: "Conflict", detail: "The run is not interrupted." },
          { status: 409, headers: { "Content-Type": "application/problem+json" } },
        ),
      ["Completed"],
      [],
    );

    await expect(resumeWorkflowRun(RUN, signal(), { sleep: noWait })).rejects.toMatchObject({
      code: "VALIDATION_ERROR",
      message: "The run is not interrupted.",
    });
    expect(counts()).toEqual({ resumes: 1, starts: 0, reads: 0 });
  });

  it("does not retry a resume that failed in transit, since that could resume twice", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { counts } = serveResume(() => HttpResponse.error(), ["Completed"], []);

    await expect(resumeWorkflowRun(RUN, signal(), { sleep: noWait })).rejects.toMatchObject({
      code: "NETWORK_ERROR",
    });
    expect(counts().resumes).toBe(1);
  });
});
