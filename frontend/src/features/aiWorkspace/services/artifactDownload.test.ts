import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { server } from "../../../test/server";
import type { ArtifactSummary } from "../types";
import { getArtifactFileName, saveRunArtifact } from "./artifactDownload";

const RUN = { projectId: "p1", runId: "r1" };
const DECK: ArtifactSummary = {
  id: "a1",
  key: "generated/slides/overview.pptx",
  contentType: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  sizeBytes: 3,
  partial: false,
};

const originalCreateObjectURL = URL.createObjectURL;
const originalRevokeObjectURL = URL.revokeObjectURL;

afterEach(() => {
  vi.restoreAllMocks();
  Object.assign(URL, {
    createObjectURL: originalCreateObjectURL,
    revokeObjectURL: originalRevokeObjectURL,
  });
});

describe("getArtifactFileName", () => {
  it.each([
    ["generated/slides/overview.pptx", "overview.pptx"],
    ["report.txt", "report.txt"],
    ["generated/", "generated"],
  ])("saves %s as %s", (key, expected) => {
    expect(getArtifactFileName({ ...DECK, key })).toBe(expected);
  });
});

describe("saveRunArtifact", () => {
  it("fetches the artifact and hands it to the browser as a download named after the file", async () => {
    server.use(
      http.get(
        "*/api/projects/p1/runs/r1/artifacts/a1/content",
        () => new HttpResponse(new Uint8Array([1, 2, 3])),
      ),
    );
    const createObjectURL = vi.fn<(content: Blob) => string>(() => "blob:deck");
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const downloads: { name: string; href: string }[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      downloads.push({ name: this.download, href: this.href });
    });

    await saveRunArtifact(RUN, DECK);

    expect(downloads).toEqual([{ name: "overview.pptx", href: "blob:deck" }]);
    // The saved file carries the media type the backend reported for it.
    expect(createObjectURL.mock.calls[0][0].type).toBe(DECK.contentType);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:deck");
  });

  it("does not start a download when the artifact cannot be fetched", async () => {
    server.use(
      http.get(
        "*/api/projects/p1/runs/r1/artifacts/a1/content",
        () => new HttpResponse(null, { status: 404 }),
      ),
    );
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);

    await expect(saveRunArtifact(RUN, DECK)).rejects.toMatchObject({ code: "NOT_FOUND" });
    expect(click).not.toHaveBeenCalled();
  });
});
