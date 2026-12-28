import { downloadRunArtifact } from "../api/runsApi";
import type { ArtifactSummary, RunReference } from "../types";

/** The file name to save as: the last segment of the artifact's path in the run. */
export function getArtifactFileName(artifact: ArtifactSummary): string {
  return artifact.key.split("/").filter(Boolean).at(-1) ?? artifact.key;
}

/** Hands content to the browser as a download under `fileName`. */
export function saveBlobAsFile(content: Blob, fileName: string): void {
  const objectUrl = URL.createObjectURL(content);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = fileName;
  link.click();
  // The click starts the download synchronously; the URL is not needed after that.
  URL.revokeObjectURL(objectUrl);
}

/** Fetches an artifact with the person's credentials and hands it to the browser as a download. */
export async function saveRunArtifact(run: RunReference, artifact: ArtifactSummary): Promise<void> {
  const content = await downloadRunArtifact(run.projectId, run.runId, artifact.id);
  const file =
    artifact.contentType && content.type !== artifact.contentType
      ? new Blob([content], { type: artifact.contentType })
      : content;
  saveBlobAsFile(file, getArtifactFileName(artifact));
}
