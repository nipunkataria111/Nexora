import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { AppError } from "../../../errors";
import { server } from "../../../test/server";
import {
  classifyResumeError,
  describeNotResumable,
  describeResumeFailure,
  describeResumeReason,
  RESUME_ALREADY_RUNNING_MESSAGE,
  RESUME_FAILED_MESSAGE,
  RESUME_FORBIDDEN_MESSAGE,
  RESUME_NOT_FOUND_MESSAGE,
  RESUME_STARTER_ONLY_MESSAGE,
} from "./runResume";

const RUN = { projectId: "p", runId: "r" };

/** What `apiRequest` throws for a refused request: the status and the backend's problem code. */
function refusal(code: AppError["code"], status: number, problemCode = "", message = "Raw detail") {
  return new AppError(code, message, { status, problemCode });
}

describe("describeResumeReason", () => {
  it.each([
    ["run.configuration_changed", "The project's configuration changed after this run started."],
    [
      "run.side_effect_indeterminate",
      "The step that stopped had already used a tool, so running it again could repeat what it did.",
    ],
    ["run.checkpoint_unavailable", "The run stopped before it saved a point to continue from."],
  ])("words %s for people", (reason, text) => {
    expect(describeResumeReason(reason)).toBe(text);
    expect(describeNotResumable(reason)).toBe(`It can't be resumed: ${text}`);
  });

  it.each([undefined, "", "run.brand_new_reason"])(
    "never shows %j as it is: a general sentence instead",
    (reason) => {
      expect(describeResumeReason(reason)).toBe(
        "The platform doesn't allow this run to be resumed.",
      );
    },
  );
});

describe("classifyResumeError", () => {
  it.each([
    [refusal("VALIDATION_ERROR", 409, "run.not_resumable"), "not_resumable"],
    [refusal("VALIDATION_ERROR", 409, "run.already_running"), "already_running"],
    [refusal("NOT_FOUND", 404, "run.not_found"), "not_found"],
    [refusal("NOT_FOUND", 404), "not_found"],
    [refusal("FORBIDDEN", 403, "auth.forbidden"), "forbidden"],
    [refusal("VALIDATION_ERROR", 409, "config.drift"), "other"],
    [refusal("SERVER_ERROR", 500), "other"],
    [new AppError("NETWORK_ERROR", "offline"), "other"],
  ] as const)("reads %# as %s", (error, kind) => {
    expect(classifyResumeError(error)).toBe(kind);
  });
});

describe("describeResumeFailure", () => {
  it("explains a missing permission", async () => {
    await expect(describeResumeFailure(refusal("FORBIDDEN", 403), RUN)).resolves.toEqual({
      kind: "forbidden",
      message: RESUME_FORBIDDEN_MESSAGE,
    });
  });

  it("explains that a run using its starter's own account is theirs to resume", async () => {
    await expect(
      describeResumeFailure(refusal("FORBIDDEN", 403, "run.starter_only"), RUN),
    ).resolves.toEqual({ kind: "forbidden", message: RESUME_STARTER_ONLY_MESSAGE });
  });

  it("recognizes a run that is already running and a run that is gone", async () => {
    await expect(
      describeResumeFailure(refusal("VALIDATION_ERROR", 409, "run.already_running"), RUN),
    ).resolves.toEqual({ kind: "already_running", message: RESUME_ALREADY_RUNNING_MESSAGE });
    await expect(
      describeResumeFailure(refusal("NOT_FOUND", 404, "run.not_found"), RUN),
    ).resolves.toEqual({ kind: "not_found", message: RESUME_NOT_FOUND_MESSAGE });
  });

  it("reads the run again for the reason when the backend refuses to resume it", async () => {
    server.use(
      http.get("*/api/projects/p/runs/r", () =>
        HttpResponse.json({
          id: "r",
          status: "Failed",
          canResume: false,
          resumeReason: "run.configuration_changed",
        }),
      ),
    );

    await expect(
      describeResumeFailure(refusal("VALIDATION_ERROR", 409, "run.not_resumable"), RUN),
    ).resolves.toEqual({
      kind: "not_resumable",
      message: "It can't be resumed: The project's configuration changed after this run started.",
    });
  });

  it("keeps the reason general when the run cannot be read again", async () => {
    server.use(http.get("*/api/projects/p/runs/r", () => new HttpResponse(null, { status: 404 })));

    await expect(
      describeResumeFailure(refusal("VALIDATION_ERROR", 409, "run.not_resumable"), RUN),
    ).resolves.toEqual({
      kind: "not_resumable",
      message: "It can't be resumed: The platform doesn't allow this run to be resumed.",
    });
  });

  it("shows a connection or server problem as written for people, and hides any other raw message", async () => {
    await expect(
      describeResumeFailure(new AppError("NETWORK_ERROR", "We couldn't reach the server."), RUN),
    ).resolves.toEqual({ kind: "other", message: "We couldn't reach the server." });
    await expect(
      describeResumeFailure(
        refusal("VALIDATION_ERROR", 409, "config.drift", "Raw backend text"),
        RUN,
      ),
    ).resolves.toEqual({ kind: "other", message: RESUME_FAILED_MESSAGE });
  });
});
