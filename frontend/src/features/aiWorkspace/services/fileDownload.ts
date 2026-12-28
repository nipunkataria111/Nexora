/** Hands text to the browser as a file download, with a byte-order mark so spreadsheets read it as UTF-8. */
export function saveTextFile(fileName: string, text: string, mediaType: string): void {
  const file = new Blob(["﻿", text], { type: `${mediaType};charset=utf-8` });
  const objectUrl = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = fileName;
  link.click();
  // The click starts the download synchronously; the URL is not needed after that.
  URL.revokeObjectURL(objectUrl);
}

/** "Requirements summary" → "requirements-summary", safe to use as a file name. */
export function toFileNameStem(title: string): string {
  const stem = title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return stem || "results";
}
