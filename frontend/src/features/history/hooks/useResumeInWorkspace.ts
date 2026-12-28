import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { reportError, toAppError } from "../../../errors";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { resumeRun } from "../../aiWorkspace/api/runsApi";
import {
  describeResumeFailure,
  RESUME_WORKSPACE_BUSY_MESSAGE,
} from "../../aiWorkspace/services/runResume";
import { selectIsBusy } from "../../aiWorkspace/store/aiWorkspaceSlice";
import { followResumedRun } from "../../aiWorkspace/store/aiWorkspaceThunks";
import type { JournalEntry, RunSnapshot } from "../../aiWorkspace/types";
import { toastShown } from "../../notifications";
import type { WorkflowSummary } from "../../workflows";
import { fetchRunJournal } from "../api/historyApi";
import { buildRunJournal } from "../journal/buildJournal";
import type { RunRequest } from "../types";

interface ResumeInWorkspaceOptions {
  projectId: string | null;
  /** The workflow whose runs are listed. */
  workflow: WorkflowSummary | null;
  /** Opens a listed run's details, for a resumed run the AI Workspace can't take over. */
  openRunDetails: (runId: string) => void;
  /** Re-reads the run list. */
  refreshRuns: () => void;
}

const UNKNOWN_REQUEST: RunRequest = { prompt: "", documents: [] };

interface RunSoFar {
  request: RunRequest;
  journal: JournalEntry[];
}

/** What the run was asked and has done, from its journal. The resume goes on if it can't be read. */
export async function readRunSoFar(projectId: string, runId: string): Promise<RunSoFar> {
  try {
    const events = await fetchRunJournal(projectId, runId);
    return {
      request: buildRunJournal(events, { isRunActive: true }).request ?? UNKNOWN_REQUEST,
      journal: events.map(({ sequence, type, timestamp, data }) => ({
        sequence,
        type,
        data,
        ...(timestamp ? { timestamp } : {}),
      })),
    };
  } catch (thrownError) {
    reportError(toAppError(thrownError), { action: "history/readResumedRun" });
    return { request: UNKNOWN_REQUEST, journal: [] };
  }
}

/**
 * Resume on the History run list. The listed run is continued (never a new one) and then runs in
 * the AI Workspace, from the step it stopped at, like a run started there. A refusal is explained
 * where the person is. One run is resumed at a time: the ref answers a second click at once, the
 * state is what the buttons show.
 */
export function useResumeInWorkspace({
  projectId,
  workflow,
  openRunDetails,
  refreshRuns,
}: ResumeInWorkspaceOptions) {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const isWorkspaceBusy = useAppSelector(selectIsBusy);
  const resumeInFlight = useRef<string | null>(null);
  const [resumingRunIds, setResumingRunIds] = useState<ReadonlySet<string>>(new Set());
  const [resumeFailureMessage, setResumeFailureMessage] = useState<string | null>(null);
  // Someone who has left History meanwhile is not taken anywhere.
  const isOnHistory = useRef(true);
  useEffect(() => {
    isOnHistory.current = true;
    return () => {
      isOnHistory.current = false;
    };
  }, []);

  /** Hands the resumed run to the AI Workspace and goes there. */
  const openInWorkspace = useCallback(
    async (
      runProjectId: string,
      runWorkflow: WorkflowSummary,
      runId: string,
      snapshot: RunSnapshot | null,
    ) => {
      const { request, journal } = await readRunSoFar(runProjectId, runId);
      const isHandedOver = dispatch(
        followResumedRun({
          run: { projectId: runProjectId, runId },
          workflowId: runWorkflow.id,
          workflowName: runWorkflow.name,
          snapshot,
          prompt: request.prompt,
          documents: request.documents.map((document) => ({
            id: document.documentId,
            fileName: document.name,
          })),
          journal,
        }),
      );
      if (!isOnHistory.current) return;
      // A request sent in the AI Workspace meanwhile keeps it; the run is followed here instead.
      if (isHandedOver) void navigate(ROUTE_PATHS.aiWorkspace);
      else openRunDetails(runId);
    },
    [dispatch, navigate, openRunDetails],
  );

  const resume = useCallback(
    async (runId: string) => {
      if (!projectId || !workflow || resumeInFlight.current) return;
      setResumeFailureMessage(null);
      // Checked before asking: a run resumed now would run with nothing on screen to follow it.
      if (isWorkspaceBusy) {
        setResumeFailureMessage(RESUME_WORKSPACE_BUSY_MESSAGE);
        return;
      }
      resumeInFlight.current = runId;
      setResumingRunIds(new Set([runId]));
      try {
        const snapshot = await resumeRun(projectId, runId);
        dispatch(toastShown("The run was resumed from where it stopped.", "success"));
        await openInWorkspace(projectId, workflow, runId, snapshot);
      } catch (thrownError) {
        const error = toAppError(thrownError);
        reportError(error, { action: "history/resumeRun" });
        const failure = await describeResumeFailure(error, { projectId, runId });
        // Someone else resumed it first: it is working, so it is followed all the same.
        if (failure.kind === "already_running") {
          await openInWorkspace(projectId, workflow, runId, null);
        } else {
          setResumeFailureMessage(failure.message);
        }
      } finally {
        resumeInFlight.current = null;
        setResumingRunIds(new Set());
        // The list shows what the backend now says: the run's status and whether it still resumes.
        if (isOnHistory.current) refreshRuns();
      }
    },
    [dispatch, isWorkspaceBusy, openInWorkspace, projectId, refreshRuns, workflow],
  );

  return { resume, resumingRunIds, resumeFailureMessage };
}
