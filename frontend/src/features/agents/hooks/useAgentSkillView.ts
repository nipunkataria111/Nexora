import { useCallback, useEffect, useMemo, useState } from "react";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import {
  loadSkillDetail,
  selectSkillDetail,
  SKILL_ENTRY_FILE_NAME,
  useSkillTest,
  type SkillDetail,
} from "../../skills";
import {
  loadAgentDetail,
  loadAgentSkills,
  selectAgentDetail,
  selectAgentDetailError,
  selectAgentDetailStatus,
} from "../store/agentsSlice";
import { useProjectReadyEffect } from "../../projects";
import { useNamedAgentSkills } from "./useNamedAgentSkills";

/**
 * Read-only view of one of an agent's skills, as the agent uses it: its own copy when it has one
 * (from `…/agents/{agentId}/skills`), otherwise the Skill Library original. `skillId` is the id the
 * agent lists the skill under (its copy's id when it has one).
 */
export function useAgentSkillView(agentId: string, skillId: string) {
  const dispatch = useAppDispatch();
  const storedAgent = useAppSelector((state) => selectAgentDetail(state, agentId));
  const agentStatus = useAppSelector((state) => selectAgentDetailStatus(state, agentId));
  const agentError = useAppSelector((state) => selectAgentDetailError(state, agentId));
  const nameSkills = useNamedAgentSkills(storedAgent ? [storedAgent.skills] : []);
  const agent = useMemo(
    () => (storedAgent ? { ...storedAgent, skills: nameSkills(storedAgent.skills) } : null),
    [nameSkills, storedAgent],
  );
  const skillReference =
    agent?.skills.find((agentSkillRef) => agentSkillRef.id === skillId) ?? null;
  // An agent's own copy has no Skill Library entry under its id; its original does (when known).
  const librarySkillId = skillReference ? skillReference.baseSkillId : skillId;
  const librarySkill = useAppSelector((state) => selectSkillDetail(state, librarySkillId));
  const [agentSkill, setAgentSkill] = useState<SkillDetail | null>(null);
  const [skillError, setSkillError] = useState<string | null>(null);
  const [selectedFileId, setSelectedFileId] = useState<string | null>(null);
  const [isAgentSkillChecked, setIsAgentSkillChecked] = useState(false);

  const loadSkill = useCallback(async () => {
    const agentSkills = await dispatch(loadAgentSkills(agentId))
      .unwrap()
      .catch(() => [] as SkillDetail[]);
    const matchingSkill = agentSkills.find((candidate) => candidate.id === skillId) ?? null;
    setAgentSkill(matchingSkill);
    setIsAgentSkillChecked(true);
  }, [agentId, dispatch, skillId]);

  // Not among the agent's own skills: the Skill Library original, once the agent says which.
  const needsLibrarySkill =
    isAgentSkillChecked && agentSkill === null && Boolean(storedAgent) && librarySkillId !== "";
  useEffect(() => {
    if (!needsLibrarySkill) return;
    void dispatch(loadSkillDetail(librarySkillId))
      .unwrap()
      .catch((rejection: SerializedAppError) => setSkillError(rejection.message));
  }, [dispatch, librarySkillId, needsLibrarySkill]);

  const reload = useCallback(() => {
    setSkillError(null);
    setIsAgentSkillChecked(false);
    void dispatch(loadAgentDetail(agentId));
    void loadSkill();
  }, [agentId, dispatch, loadSkill]);

  // Waits for the project list on a reload, and reloads when the project changes.
  useProjectReadyEffect(reload);

  // A copy edited in this session wins until the backend's version is reloaded.
  const skillCopy =
    skillReference?.isAgentSpecificCopy && agent?.skillCopy?.baseSkillId === librarySkillId
      ? agent.skillCopy
      : null;
  const skill = agentSkill ?? librarySkill;
  const files = skillCopy?.files ?? skill?.files ?? [];
  const activeFile =
    files.find((file) => file.id === selectedFileId) ??
    files.find((file) => file.name === SKILL_ENTRY_FILE_NAME) ??
    files[0] ??
    null;
  const skillTest = useSkillTest(librarySkillId || null);

  const isAgentLoading = !agent && (agentStatus === "idle" || agentStatus === "loading");
  const hasSkillContent = skillCopy !== null || skill !== null;

  return {
    agent,
    skillReference,
    skill,
    skillCopy,
    isLoading: isAgentLoading || (agent !== null && !hasSkillContent && !skillError),
    isAgentNotFound: agentError?.code === "NOT_FOUND",
    isSkillNotAssigned: agent !== null && skillReference === null,
    errorMessage: agentError?.message ?? (hasSkillContent ? null : skillError),
    reload,
    files,
    activeFile,
    selectFile: setSelectedFileId,
    ...skillTest,
  };
}
