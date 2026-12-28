import { useCallback, useEffect, useState } from "react";
import { toAppError } from "../../../errors";
import { fetchAgentLlmModels, fetchModelContext, type AgentModel } from "../api/agentsApi";

type ModelsState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "succeeded"; models: AgentModel[] }
  | { status: "failed"; message: string };

/** The models the provider offers right now; nothing is stored between visits. */
export function useLlmModels(projectId: string | null, configurationId: string) {
  const [modelsState, setModelsState] = useState<ModelsState>({ status: "idle" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let isCurrent = true;
    if (!projectId || !configurationId) {
      setModelsState({ status: "idle" });
      return;
    }
    setModelsState({ status: "loading" });
    fetchAgentLlmModels(projectId, configurationId).then(
      (models) => isCurrent && setModelsState({ status: "succeeded", models }),
      (loadError: unknown) =>
        isCurrent && setModelsState({ status: "failed", message: toAppError(loadError).message }),
    );
    return () => {
      isCurrent = false;
    };
  }, [attempt, configurationId, projectId]);

  return { modelsState, reloadModels: useCallback(() => setAttempt((count) => count + 1), []) };
}

export type ModelContext =
  | { status: "idle" }
  | { status: "loading" }
  /** `maxOutputTokens`: the default output limit that fits this model. */
  | { status: "ready"; modelId: string; contextTokens: number; maxOutputTokens: number | null }
  | { status: "unavailable"; message: string };

const NOT_REPORTED = "The provider doesn't report this model's context window.";

/** The selected model's context capacity, discovered from the provider. */
export function useModelContext(
  projectId: string | null,
  configurationId: string,
  modelId: string,
): ModelContext {
  const [context, setContext] = useState<ModelContext>({ status: "idle" });

  useEffect(() => {
    let isCurrent = true;
    if (!projectId || !configurationId || !modelId) {
      setContext({ status: "idle" });
      return;
    }
    setContext({ status: "loading" });
    fetchModelContext(projectId, configurationId, modelId).then(
      ({ contextTokens, maxOutputTokens }) => {
        if (!isCurrent) return;
        setContext(
          contextTokens === null
            ? { status: "unavailable", message: NOT_REPORTED }
            : { status: "ready", modelId, contextTokens, maxOutputTokens },
        );
      },
      (loadError: unknown) =>
        isCurrent && setContext({ status: "unavailable", message: toAppError(loadError).message }),
    );
    return () => {
      isCurrent = false;
    };
  }, [configurationId, modelId, projectId]);

  return context;
}
