import type { RunReference } from "../types";
import type { RequirementRecord } from "../results/requirementsResult";
import { CapabilityUnavailableError } from "./capabilityUnavailable";

/**
 * Saving an edited requirement of a run's result.
 *
 * PENDING BACKEND: runs have no structured result and no endpoint to change one (see
 * docs/backend-integration-gaps.md), so the adapter refuses and the edit dialog says so.
 */
export interface RequirementsService {
  saveRequirement(
    run: RunReference | null,
    requirement: RequirementRecord,
    signal?: AbortSignal,
  ): Promise<void>;
}

export const unavailableRequirementsService: RequirementsService = {
  saveRequirement: () =>
    Promise.reject(new CapabilityUnavailableError("Saving requirement changes")),
};

let registeredService: RequirementsService = unavailableRequirementsService;

export function registerRequirementsService(service: RequirementsService): void {
  registeredService = service;
}

export function getRequirementsService(): RequirementsService {
  return registeredService;
}
