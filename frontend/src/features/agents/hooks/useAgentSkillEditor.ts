import { useEffect, useMemo } from "react";
import { useNavigate } from "react-router";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import {
  loadSkillDetail,
  selectSkillDetail,
  useSkillFileDrafts,
  useSkillTest,
  type SkillFile,
} from "../../skills";
import { buildAgentEditorPath, NEW_AGENT_DRAFT_KEY } from "../agentRoutes";
import {
  editorDraftSkillCopySaved,
  selectAgentDetail,
  selectAgentEditorDraft,
} from "../store/agentsSlice";
import { isAgentSkillCopyId } from "../agentSkillReferences";
import type { AgentEditorLocationState } from "./useAgentEditor";
import { useSavedSkillCopy } from "./useSavedSkillCopy";

const NO_FILES: SkillFile[] = [];

/**
 * Edits an agent-specific copy of the selected skill. Works on the in-progress agent draft;
 * saving writes the copy back to the draft (the Skill Library original is never changed).
 */
export function useAgentSkillEditor(agentId: string | null) {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const draftKey = agentId ?? NEW_AGENT_DRAFT_KEY;
  const draft = useAppSelector(selectAgentEditorDraft);
  const activeDraft = draft?.draftKey === draftKey ? draft : null;
  const skillId = activeDraft?.formValues.skillId ?? "";
  // An agent copy whose original isn't known is chosen by its own id, which isn't in the library.
  const isCopyChosen = useAppSelector((state) =>
    agentId ? isAgentSkillCopyId(selectAgentDetail(state, agentId)?.skills ?? [], skillId) : false,
  );
  const librarySkillId = isCopyChosen ? "" : skillId;
  const librarySkill = useAppSelector((state) =>
    librarySkillId ? selectSkillDetail(state, librarySkillId) : null,
  );

  const editorPath = buildAgentEditorPath(agentId);
  const returnState: AgentEditorLocationState = { isReturningFromSkillEditor: true };

  // Without a draft and a chosen skill there is nothing to edit — go back to the form.
  useEffect(() => {
    if (!activeDraft || !skillId) navigate(editorPath, { replace: true });
  }, [activeDraft, editorPath, navigate, skillId]);

  const hasLibrarySkill = librarySkill !== null;
  useEffect(() => {
    if (librarySkillId && !hasLibrarySkill) void dispatch(loadSkillDetail(librarySkillId));
  }, [dispatch, hasLibrarySkill, librarySkillId]);

  // Edits start from this draft's copy, else the agent's saved copy, else the library original.
  // With the Skill Library's version chosen over the agent's copy, edits start from the library's.
  const usesLibraryVersion = Boolean(activeDraft?.useLibrarySkill);
  const { savedCopy: agentCopy, isLoadingCopy: isLoadingAgentCopy } = useSavedSkillCopy(
    agentId,
    skillId,
  );
  const savedCopy = usesLibraryVersion ? null : agentCopy;
  const isLoadingCopy = !usesLibraryVersion && isLoadingAgentCopy;
  // What the copy is based on: the original, or the saved copy itself when that isn't known.
  const skill = librarySkill ?? (isCopyChosen ? savedCopy : null);
  const draftCopyFiles = activeDraft?.skillCopy?.files;
  const isWaitingForCopy = isLoadingCopy && !draftCopyFiles;
  const savedFiles = useMemo(
    // The drafts take the first files they get, so none are given until the saved copy is read.
    () =>
      isWaitingForCopy
        ? NO_FILES
        : (draftCopyFiles ?? savedCopy?.files ?? skill?.files ?? NO_FILES),
    [draftCopyFiles, isWaitingForCopy, savedCopy?.files, skill?.files],
  );
  const fileDrafts = useSkillFileDrafts(savedFiles);
  // Tests run on Skill Library skills only.
  const skillTest = useSkillTest(librarySkill?.id ?? null);

  function discardChanges() {
    fileDrafts.resetFiles();
    skillTest.resetTest();
  }

  function saveCopy() {
    if (!skill) return;
    dispatch(
      editorDraftSkillCopySaved({
        // The form's skill: the original's id, or the copy's own id when that isn't known.
        baseSkillId: skillId,
        baseSkillVersion: skill.version,
        files: fileDrafts.files.map((file) => ({ ...file })),
      }),
    );
    dispatch(
      toastShown("Agent-specific copy saved. It's used when you save the agent.", "success"),
    );
    navigate(editorPath, { state: returnState });
  }

  return {
    skill,
    /** The copy's own name once the agent has saved one. */
    skillName: savedCopy?.name ?? skill?.name ?? "",
    agentName: activeDraft?.formValues.name ?? "",
    isLoading: !fileDrafts.isReady || isWaitingForCopy,
    files: fileDrafts.files,
    activeFile: fileDrafts.activeFile,
    selectFile: fileDrafts.selectFile,
    updateActiveFileContent: fileDrafts.updateActiveFileContent,
    uploadFile: fileDrafts.uploadFile,
    isDirty: fileDrafts.isDirty,
    ...skillTest,
    discardChanges,
    saveCopy,
    goBack: () => navigate(editorPath, { state: returnState }),
    editorPath,
    returnState,
  };
}
