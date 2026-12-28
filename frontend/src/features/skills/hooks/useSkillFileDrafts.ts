import { useEffect, useMemo, useState } from "react";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { SKILL_ENTRY_FILE_NAME, type SkillFile } from "../types";

/** A skill has one file, its SKILL.md; an upload replaces its content. */
export const ALLOWED_SKILL_FILE_EXTENSIONS = [".md"] as const;
const MAX_UPLOAD_BYTES = 256 * 1024;

function hasAllowedExtension(fileName: string): boolean {
  const lowerCaseName = fileName.toLowerCase();
  return ALLOWED_SKILL_FILE_EXTENSIONS.some((extension) => lowerCaseName.endsWith(extension));
}

function cloneFiles(files: readonly SkillFile[]): SkillFile[] {
  return files.map((file) => ({ ...file }));
}

function pickEntryFileId(files: readonly SkillFile[]): string | null {
  return (files.find((file) => file.name === SKILL_ENTRY_FILE_NAME) ?? files[0])?.id ?? null;
}

/**
 * Working copy of a skill's SKILL.md for an editor: edit it or replace it with an uploaded .md,
 * plus a dirty flag against the saved file. Starts once `savedFiles` arrive and can be reset.
 */
export function useSkillFileDrafts(savedFiles: readonly SkillFile[]) {
  const dispatch = useAppDispatch();
  const [files, setFiles] = useState<SkillFile[] | null>(null);
  const [activeFileId, setActiveFileId] = useState<string | null>(null);

  useEffect(() => {
    if (files === null && savedFiles.length > 0) {
      setFiles(cloneFiles(savedFiles));
      setActiveFileId(pickEntryFileId(savedFiles));
    }
  }, [files, savedFiles]);

  const workingFiles = files ?? [];
  const activeFile = workingFiles.find((file) => file.id === activeFileId) ?? null;
  const isDirty = useMemo(
    () =>
      files !== null &&
      (files.length !== savedFiles.length ||
        files.some((file, fileIndex) => {
          const savedFile = savedFiles[fileIndex];
          return !savedFile || savedFile.name !== file.name || savedFile.content !== file.content;
        })),
    [files, savedFiles],
  );

  function replaceContent(fileId: string | null, nextContent: string) {
    setFiles((currentFiles) =>
      (currentFiles ?? []).map((file) =>
        file.id === fileId ? { ...file, content: nextContent } : file,
      ),
    );
  }

  async function uploadFile(uploadedFile: File) {
    if (!hasAllowedExtension(uploadedFile.name)) {
      dispatch(
        toastShown(
          `Only ${ALLOWED_SKILL_FILE_EXTENSIONS.join(" ")} files can be uploaded.`,
          "error",
        ),
      );
      return;
    }
    if (uploadedFile.size > MAX_UPLOAD_BYTES) {
      dispatch(toastShown("Files must be 256 KB or smaller.", "error"));
      return;
    }
    const entryFileId = pickEntryFileId(workingFiles);
    replaceContent(entryFileId, await uploadedFile.text());
    setActiveFileId(entryFileId);
    dispatch(toastShown(`${SKILL_ENTRY_FILE_NAME} replaced with ${uploadedFile.name}.`, "success"));
  }

  return {
    isReady: files !== null,
    files: workingFiles,
    activeFile,
    selectFile: setActiveFileId,
    updateActiveFileContent: (nextContent: string) => replaceContent(activeFileId, nextContent),
    /** Replaces the SKILL.md content with the uploaded .md (saved with the next save). */
    uploadFile: (uploadedFile: File) => void uploadFile(uploadedFile),
    isDirty,
    resetFiles: (nextFiles: readonly SkillFile[] = savedFiles) => {
      setFiles(cloneFiles(nextFiles));
      setActiveFileId(pickEntryFileId(nextFiles));
    },
  };
}
