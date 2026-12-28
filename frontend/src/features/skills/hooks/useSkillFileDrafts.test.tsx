import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { Provider } from "react-redux";
import { describe, expect, it } from "vitest";
import { createAppStore } from "../../../store/store";
import type { SkillFile } from "../types";
import { useSkillFileDrafts } from "./useSkillFileDrafts";

const SAVED_FILES: SkillFile[] = [
  { id: "entry", name: "SKILL.md", content: "# Skill", isLocked: true },
];

function renderDrafts(savedFiles: readonly SkillFile[] = SAVED_FILES) {
  const store = createAppStore();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <Provider store={store}>{children}</Provider>
  );
  const hook = renderHook(() => useSkillFileDrafts(savedFiles), { wrapper });
  const toastMessages = () =>
    store.getState().notifications.toasts.map((toast: { message: string }) => toast.message);
  return { ...hook, toastMessages };
}

describe("useSkillFileDrafts", () => {
  it("starts from the saved files with SKILL.md selected, and tracks edits as dirty", async () => {
    const { result } = renderDrafts();
    await waitFor(() => expect(result.current.isReady).toBe(true));
    expect(result.current.activeFile?.name).toBe("SKILL.md");
    expect(result.current.isDirty).toBe(false);

    act(() => result.current.updateActiveFileContent("# Changed"));
    expect(result.current.activeFile?.content).toBe("# Changed");
    expect(result.current.isDirty).toBe(true);

    act(() => result.current.resetFiles());
    expect(result.current.isDirty).toBe(false);
  });

  it("rejects uploads with the wrong type or too large, and replaces SKILL.md with a valid .md", async () => {
    const { result, toastMessages } = renderDrafts();
    await waitFor(() => expect(result.current.isReady).toBe(true));

    act(() => result.current.uploadFile(new File(["x"], "script.py")));
    act(() => result.current.uploadFile(new File(["x".repeat(256 * 1024 + 1)], "big.md")));
    expect(toastMessages()).toEqual([
      "Only .md files can be uploaded.",
      "Files must be 256 KB or smaller.",
    ]);

    act(() => result.current.uploadFile(new File(["# Uploaded"], "other.md")));
    await waitFor(() => expect(result.current.activeFile?.content).toBe("# Uploaded"));
    // Still one SKILL.md: the upload replaced its content.
    expect(result.current.files).toEqual([
      { id: "entry", name: "SKILL.md", content: "# Uploaded", isLocked: true },
    ]);
    expect(result.current.isDirty).toBe(true);
  });

  it("waits until saved files arrive", () => {
    const { result } = renderDrafts([]);
    expect(result.current.isReady).toBe(false);
    expect(result.current.activeFile).toBeNull();
  });
});
