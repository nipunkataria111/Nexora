import { useEffect, useRef, useState } from "react";
import { toAppError } from "../../../errors";
import { testSkill } from "../api/skillsApi";

export type SkillTestState =
  | { status: "idle" }
  | { status: "running" }
  | { status: "succeeded"; output: string }
  | { status: "failed"; message: string };

/**
 * Owns the Test Skill panel. `POST /skills/{id}/test` runs the saved skill (unsaved edits aren't
 * part of the run). `skillId` is null until the skill is known.
 */
export function useSkillTest(skillId: string | null) {
  const [testState, setTestState] = useState<SkillTestState>({ status: "idle" });
  const [isTestPanelOpen, setIsTestPanelOpen] = useState(false);
  const isMountedRef = useRef(true);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  async function runTest() {
    setIsTestPanelOpen(true);
    if (!skillId || testState.status === "running") return;
    setTestState({ status: "running" });
    try {
      const output = await testSkill(skillId);
      if (isMountedRef.current) setTestState({ status: "succeeded", output });
    } catch (thrownError) {
      if (isMountedRef.current) {
        setTestState({ status: "failed", message: toAppError(thrownError).message });
      }
    }
  }

  return {
    testState,
    canRunTest: skillId !== null,
    runTest: () => void runTest(),
    resetTest: () => setTestState({ status: "idle" }),
    isTestPanelOpen,
    toggleTestPanel: () => setIsTestPanelOpen((wasOpen) => !wasOpen),
  };
}
