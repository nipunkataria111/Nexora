import { afterEach, describe, expect, it, vi } from "vitest";
import {
  MAX_ATTACHMENTS,
  MAX_ATTACHMENT_BYTES,
  createAttachment,
  formatFileSize,
  getAttachmentFile,
  revokeAttachmentPreviews,
  validateAttachmentFiles,
} from "./attachmentRules";

function buildFile(name: string, sizeBytes = 100, type = "application/pdf"): File {
  const file = new File(["x"], name, { type });
  Object.defineProperty(file, "size", { value: sizeBytes });
  return file;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("validateAttachmentFiles", () => {
  it("accepts supported files", () => {
    const files = [buildFile("prd.pdf"), buildFile("spec.DOCX")];

    expect(validateAttachmentFiles(files, 0)).toEqual({ accepted: files, errors: [] });
  });

  it("rejects types the document service can't ingest", () => {
    const { accepted, errors } = validateAttachmentFiles(
      [buildFile("notes.txt"), buildFile("shot.png", 10, "image/png")],
      0,
    );

    expect(accepted).toEqual([]);
    expect(errors).toEqual([
      "notes.txt isn't a supported file type.",
      "shot.png isn't a supported file type.",
    ]);
  });

  it("rejects unsupported types and says which file", () => {
    const { accepted, errors } = validateAttachmentFiles([buildFile("malware.exe")], 0);

    expect(accepted).toEqual([]);
    expect(errors).toEqual(["malware.exe isn't a supported file type."]);
  });

  it("rejects files over the size limit", () => {
    const { accepted, errors } = validateAttachmentFiles(
      [buildFile("huge.pdf", MAX_ATTACHMENT_BYTES + 1)],
      0,
    );

    expect(accepted).toEqual([]);
    expect(errors).toEqual(["huge.pdf is larger than 10 MB."]);
  });

  it("stops at the attachment limit, counting files already attached", () => {
    const files = [buildFile("a.pdf"), buildFile("b.pdf"), buildFile("c.pdf")];

    const { accepted, errors } = validateAttachmentFiles(files, MAX_ATTACHMENTS - 2);

    expect(accepted.map((file) => file.name)).toEqual(["a.pdf", "b.pdf"]);
    expect(errors).toEqual([`You can attach up to ${MAX_ATTACHMENTS} files.`]);
  });

  it("keeps the valid files when others are rejected", () => {
    const { accepted, errors } = validateAttachmentFiles(
      [buildFile("good.pdf"), buildFile("bad.zip")],
      0,
    );

    expect(accepted.map((file) => file.name)).toEqual(["good.pdf"]);
    expect(errors).toHaveLength(1);
  });
});

describe("formatFileSize", () => {
  it.each([
    [512, "512 B"],
    [2048, "2 KB"],
    [1_572_864, "1.5 MB"],
  ])("formats %i bytes as %s", (sizeBytes, expected) => {
    expect(formatFileSize(sizeBytes)).toBe(expected);
  });
});

describe("attachment previews", () => {
  it("creates an object URL for previewable files and revokes it on request", () => {
    const createObjectURL = vi.fn(() => "blob:preview-1");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal("URL", { createObjectURL, revokeObjectURL });

    const attachment = createAttachment(buildFile("shot.png", 10, "image/png"));
    revokeAttachmentPreviews([attachment]);

    expect(attachment).toMatchObject({
      name: "shot.png",
      sizeBytes: 10,
      previewUrl: "blob:preview-1",
    });
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:preview-1");
  });

  it("keeps the file behind an attachment until the attachment is released", () => {
    vi.stubGlobal("URL", { createObjectURL: vi.fn(), revokeObjectURL: vi.fn() });
    const file = buildFile("spec.docx", 10, "application/msword");

    const attachment = createAttachment(file);
    expect(getAttachmentFile(attachment.id)).toBe(file);

    revokeAttachmentPreviews([attachment]);
    expect(getAttachmentFile(attachment.id)).toBeNull();
  });

  it("gives files the browser cannot preview no URL", () => {
    const createObjectURL = vi.fn(() => "blob:never");
    vi.stubGlobal("URL", { createObjectURL, revokeObjectURL: vi.fn() });

    const attachment = createAttachment(buildFile("spec.docx", 10, "application/msword"));

    expect(attachment.previewUrl).toBeNull();
    expect(createObjectURL).not.toHaveBeenCalled();
  });
});
