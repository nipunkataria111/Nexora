import { apiRequest } from "../../../api/apiClient";
import { AppError } from "../../../errors";
import { asArray, isObject } from "../../../utils/guards";
import { readOptionalNumber } from "../../llmConfigurations";
import {
  SYSTEM_LIMIT_NAMES,
  type LimitWarning,
  type SavedSystemLimits,
  type SystemLimits,
} from "../types";

const SYSTEM_LIMITS_PATH = "/system-limits";

function invalidResponse(): AppError {
  return new AppError("UNKNOWN_ERROR", "Received invalid system limits from the server.");
}

/** A limit nobody has set arrives as null; decimals (cost, temperature) may arrive as text. */
export function normalizeSystemLimits(payload: unknown): SystemLimits {
  if (!isObject(payload)) throw invalidResponse();
  return {
    maxOutputTokens: readOptionalNumber(payload.maxOutputTokens),
    maxRunTokens: readOptionalNumber(payload.maxRunTokens),
    maxRunCost: readOptionalNumber(payload.maxRunCost),
    maxTurns: readOptionalNumber(payload.maxTurns),
    maxToolCalls: readOptionalNumber(payload.maxToolCalls),
    maxConcurrentRuns: readOptionalNumber(payload.maxConcurrentRuns),
    maxTemperature: readOptionalNumber(payload.maxTemperature),
    maxOrchestrationRounds: readOptionalNumber(payload.maxOrchestrationRounds),
    maxLoopIterations: readOptionalNumber(payload.maxLoopIterations),
  };
}

function normalizeWarnings(payload: Record<string, unknown>): LimitWarning[] {
  return asArray(payload.warnings)
    .filter(isObject)
    .flatMap((warning) => {
      const limit = SYSTEM_LIMIT_NAMES.find((name) => name === warning.limit);
      const kind = warning.kind === "projects" ? "projects" : "agents";
      const count = readOptionalNumber(warning.count);
      return limit && count ? [{ limit, kind, count }] : [];
    });
}

/** Any signed-in user may read the limits: the agent form shows what it may ask for. */
export async function fetchSystemLimits(signal?: AbortSignal): Promise<SystemLimits> {
  return normalizeSystemLimits(await apiRequest(SYSTEM_LIMITS_PATH, { signal }));
}

/**
 * Replaces every limit (a null one is left unset). Only a system administrator may. Never retried:
 * it is a change. The reply says which saved agents and projects are now above a limit.
 */
export async function saveSystemLimits(
  limits: SystemLimits,
  signal?: AbortSignal,
): Promise<SavedSystemLimits> {
  const payload = await apiRequest(SYSTEM_LIMITS_PATH, { method: "PUT", body: limits, signal });
  if (!isObject(payload)) throw invalidResponse();
  return { limits: normalizeSystemLimits(payload), warnings: normalizeWarnings(payload) };
}
