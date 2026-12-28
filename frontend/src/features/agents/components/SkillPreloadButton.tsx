import { useState } from "react";
import { Button } from "../../../components/Button";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { changeAgentSkillPreload } from "../store/agentsSlice";
import type { AgentSkillReference } from "../types";

interface SkillPreloadButtonProps {
  agentId: string;
  skill: AgentSkillReference;
}

/** Turns preloading of one of the agent's skills on or off. Saved at once; applies to new runs. */
export function SkillPreloadButton({ agentId, skill }: SkillPreloadButtonProps) {
  const dispatch = useAppDispatch();
  const [isSaving, setIsSaving] = useState(false);
  const isOn = skill.preload === true;

  async function toggle() {
    setIsSaving(true);
    try {
      await dispatch(
        changeAgentSkillPreload({ agentId, skillId: skill.id, preload: !isOn }),
      ).unwrap();
      const state = isOn ? "off" : "on";
      dispatch(toastShown(`Preload turned ${state} for ${skill.name}.`, "success"));
    } catch (rejection) {
      const error = rejection as SerializedAppError;
      if (error.code !== "UNAUTHORIZED") dispatch(toastShown(error.message ?? "", "error"));
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <Button
      size="sm"
      variant={isOn ? "primary" : "secondary"}
      aria-pressed={isOn}
      aria-label={`Preload skill ${skill.name}`}
      isLoading={isSaving}
      onClick={() => void toggle()}
    >
      {isOn ? "Preload: On" : "Preload: Off"}
    </Button>
  );
}
