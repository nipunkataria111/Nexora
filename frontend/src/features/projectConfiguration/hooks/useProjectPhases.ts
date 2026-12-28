import { useCallback, useEffect, useRef, useState } from "react";
import { toAppError } from "../../../errors";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import {
  createPhase,
  deletePhase,
  fetchPhasePlan,
  reorderPhases,
  setPhaseWorkflows,
  updatePhase,
} from "../api/projectPhasesApi";
import type { NewPhase, PhaseChanges, PhasePlan, PlanPhase } from "../types";

/** One project's phase plan and the changes that can be made to it; null reads nothing. */
export function useProjectPhases(projectId: string | null) {
  const dispatch = useAppDispatch();
  const [plan, setPlan] = useState<PhasePlan | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  // Only the latest request may update state (the project can change while one is in flight).
  const latestRequestRef = useRef(0);

  const load = useCallback(async () => {
    if (!projectId) return;
    const requestNumber = latestRequestRef.current + 1;
    latestRequestRef.current = requestNumber;
    setErrorMessage(null);
    try {
      const loaded = await fetchPhasePlan(projectId);
      if (latestRequestRef.current === requestNumber) setPlan(loaded);
    } catch (loadError) {
      if (latestRequestRef.current === requestNumber) {
        setErrorMessage(toAppError(loadError).message);
      }
    }
  }, [projectId]);

  const reload = useCallback(() => void load(), [load]);

  useEffect(() => {
    setPlan(null);
    void load();
    return () => {
      latestRequestRef.current += 1;
    };
  }, [load]);

  /** Runs one change; on refusal says why and reads the plan again (it may have moved on). */
  async function change(request: () => Promise<PhasePlan>, successMessage: string) {
    setIsSaving(true);
    try {
      const changed = await request();
      latestRequestRef.current += 1;
      setPlan(changed);
      dispatch(toastShown(successMessage, "success"));
      return true;
    } catch (saveError) {
      const appError = toAppError(saveError);
      if (appError.code !== "UNAUTHORIZED") dispatch(toastShown(appError.message, "error"));
      await load();
      return false;
    } finally {
      setIsSaving(false);
    }
  }

  /** Every change needs a project; without one there is nothing on screen to change. */
  const project = projectId ?? "";

  return {
    plan,
    isLoading: plan === null && errorMessage === null,
    errorMessage: plan === null ? errorMessage : null,
    reload,
    isSaving,
    addPhase: (phase: NewPhase) =>
      change(() => createPhase(project, phase), `Phase "${phase.name}" added.`),
    savePhase: (phase: PlanPhase, changes: PhaseChanges) =>
      change(() => updatePhase(project, phase, changes), "Phase saved."),
    removePhase: (phase: PlanPhase) =>
      change(() => deletePhase(project, phase), `Phase "${phase.name}" deleted.`),
    /** Moves a phase to the place of another one (0-based). */
    movePhase: (phaseId: string, toIndex: number) => {
      const ids = (plan?.phases ?? []).map((phase) => phase.id);
      const fromIndex = ids.indexOf(phaseId);
      if (fromIndex === -1 || fromIndex === toIndex || toIndex < 0 || toIndex >= ids.length) {
        return Promise.resolve(false);
      }
      ids.splice(toIndex, 0, ...ids.splice(fromIndex, 1));
      return change(() => reorderPhases(project, ids), "Phases reordered.");
    },
    setWorkflows: (phase: PlanPhase, workflowIds: string[]) =>
      change(
        () => setPhaseWorkflows(project, phase, workflowIds),
        `Workflows of "${phase.name}" saved.`,
      ),
  };
}
