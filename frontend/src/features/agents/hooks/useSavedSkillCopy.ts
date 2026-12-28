import { useEffect, useState } from "react";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import type { SkillDetail } from "../../skills";
import { findAgentSkillCopy } from "../agentSkillReferences";
import { loadAgentSkillCopy, selectAgentDetail, selectAgentSkillCopy } from "../store/agentsSlice";

/**
 * The agent's own saved copy of the chosen Skill Library skill, or null when it uses the original
 * (or another skill is chosen). Read once from `GET …/agents/{agentId}/skills/{copyId}`;
 * `isLoadingCopy` while the agent has one that hasn't been read yet.
 */
export function useSavedSkillCopy(
  agentId: string | null,
  chosenSkillId: string,
): { savedCopy: SkillDetail | null; isLoadingCopy: boolean } {
  const dispatch = useAppDispatch();
  const copyReference = useAppSelector((state) =>
    agentId
      ? findAgentSkillCopy(selectAgentDetail(state, agentId)?.skills ?? [], chosenSkillId)
      : null,
  );
  const copyId = copyReference?.id ?? "";
  const savedCopy = useAppSelector((state) =>
    agentId && copyId ? selectAgentSkillCopy(state, agentId, copyId) : null,
  );
  const hasSavedCopy = savedCopy !== null;
  // A copy that can't be read falls back to the original rather than loading forever.
  const [failedCopyId, setFailedCopyId] = useState("");

  useEffect(() => {
    if (!agentId || !copyId || hasSavedCopy) return;
    dispatch(loadAgentSkillCopy({ agentId, skillId: copyId }))
      .unwrap()
      .catch(() => setFailedCopyId(copyId));
  }, [agentId, copyId, dispatch, hasSavedCopy]);

  return {
    savedCopy,
    isLoadingCopy: copyId !== "" && !hasSavedCopy && failedCopyId !== copyId,
  };
}
