import type { JournalEntry } from "../types";

/**
 * What ends every attempt of a run. `RunResumed` starts the next one, which asks again for
 * anything it still needs.
 */
const RUN_ATTEMPT_ENDED = /^run(failed|cancelled|interrupted|resumed)$/i;
const STEP_ATTEMPT_ENDED = /^stepfailed$/i;

/**
 * The requests (`idField`: a question's or an approval's id) of attempts that have ended: nothing
 * is waiting for them any more, though the journal never records them as answered or withdrawn.
 * A failed step ends its own requests; the run stopping or being resumed ends all made before.
 */
export function readEndedRequestIds(
  journal: readonly JournalEntry[],
  idField: "inputId" | "approvalId",
): ReadonlySet<string> {
  const endedIds = new Set<string>();
  const stepByOpenId = new Map<string, string>();
  const end = (requestId: string) => {
    endedIds.add(requestId);
    stepByOpenId.delete(requestId);
  };
  for (const entry of journal) {
    const requestId = entry.data[idField];
    if (requestId) {
      if (!endedIds.has(requestId)) stepByOpenId.set(requestId, entry.data.stepId ?? "");
    } else if (RUN_ATTEMPT_ENDED.test(entry.type)) {
      [...stepByOpenId.keys()].forEach(end);
    } else if (STEP_ATTEMPT_ENDED.test(entry.type) && entry.data.stepId) {
      for (const [openId, stepId] of [...stepByOpenId]) {
        if (stepId === entry.data.stepId) end(openId);
      }
    }
  }
  return endedIds;
}
