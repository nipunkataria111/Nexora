import { HubConnectionBuilder, LogLevel, type HubConnection } from "@microsoft/signalr";
import { apiConfig, buildApiUrl } from "../../../api/apiConfig";
import { getApiAccessToken } from "../../../auth/identityProvider";
import { reportError, toAppError } from "../../../errors";
import { AppError } from "../../../errors";
import { abortableSleep } from "../../../utils/abortableSleep";
import { fetchRunJournal } from "../api/runsApi";
import type { JournalEntry, RunReference } from "../types";
import { isSameRun, readActivityEvent, type ActivityEvent } from "./runActivity";
import type { RunEventSource } from "./runEventSource";

const activeConnections = new Map<string, HubConnection>();
const stopSubscriptions = new Map<string, () => void>();
const keyOf = (projectId: string, runId: string) => `${projectId}:${runId}`;

export function stopAllWorkflowHubConnections(): void {
  [...stopSubscriptions.values()].forEach((stop) => stop());
}

export async function decideApprovalOnHub(request: {
  projectId: string;
  runId: string;
  approvalId: string;
  approved: boolean;
  approveAllForRun: boolean;
  comment: string;
}): Promise<void> {
  const connection = activeConnections.get(keyOf(request.projectId, request.runId));
  if (!connection || connection.state !== "Connected")
    throw new Error("The live run connection is unavailable. Reopen the run and try again.");
  await invokeHumanAction(connection, "DecideApproval", request);
}

export async function provideInputOnHub(request: {
  projectId: string;
  runId: string;
  inputId: string;
  response: string | null;
  selectedOptions: string[];
}): Promise<void> {
  const connection = activeConnections.get(keyOf(request.projectId, request.runId));
  if (!connection || connection.state !== "Connected")
    throw new Error("The live run connection is unavailable. Reopen the run and try again.");
  await invokeHumanAction(connection, "ProvideInput", request);
}

async function invokeHumanAction(
  connection: HubConnection,
  method: string,
  request: object,
): Promise<void> {
  try {
    await connection.invoke(method, request);
  } catch (error) {
    const message = error instanceof Error ? error.message : "";
    if (/forbidden|unauthori[sz]ed|permission|access denied/i.test(message)) {
      throw new AppError("FORBIDDEN", "You don't have permission to respond to this run.", error);
    }
    if (/stale|already resolved|already answered|no longer open|not found|closed/i.test(message)) {
      throw new AppError(
        "NOT_FOUND",
        "This request is no longer open. Refresh the run to see its latest state.",
        error,
      );
    }
    throw error;
  }
}

export interface WorkflowHubEvent {
  eventId: string;
  eventType: string;
  runId: string;
  projectId: string;
  sequence: number;
  occurredAt: string;
  data: Record<string, unknown>;
}

export function workflowHubUrl(): string {
  const configured = (import.meta.env.VITE_WORKFLOW_HUB_URL ?? "").trim();
  if (configured) return new URL(configured, window.location.origin).toString();
  const apiUrl = new URL(buildApiUrl("/"));
  const basePath = apiUrl.pathname.replace(/\/$/, "");
  const versionedBase = basePath.replace(/\/api(?:\/v\d+)?$/i, "");
  apiUrl.pathname = `${versionedBase}/hubs/workflows`;
  apiUrl.search = "";
  return apiUrl.toString();
}

function journalEntry(event: WorkflowHubEvent): JournalEntry {
  const data: Record<string, string> = {};
  Object.entries(event.data ?? {}).forEach(([key, value]) => {
    if (value !== undefined && value !== null)
      data[key] = typeof value === "string" ? value : JSON.stringify(value);
  });
  return { sequence: event.sequence, type: event.eventType, data, timestamp: event.occurredAt };
}

function createConnection(): HubConnection {
  return new HubConnectionBuilder()
    .withUrl(workflowHubUrl(), { accessTokenFactory: getApiAccessToken })
    .withAutomaticReconnect()
    .configureLogging(LogLevel.Error)
    .build();
}

export function createSignalRRunEventSource(
  options: {
    enabled?: boolean;
    connectionFactory?: () => HubConnection;
    readJournal?: (
      run: RunReference,
      after: number,
      signal: AbortSignal,
    ) => Promise<JournalEntry[]>;
  } = {},
): RunEventSource {
  const connectionFactory = options.connectionFactory ?? createConnection;
  const readJournal =
    options.readJournal ??
    ((run, after, signal) => fetchRunJournal(run.projectId, run.runId, after, 500, signal));
  return {
    async follow(run, listener, signal, finished) {
      const connection = connectionFactory();
      const connectionKey = keyOf(run.projectId, run.runId);
      let lastSequence = 0;
      const seenIds = new Set<string>();
      const pending = new Map<number, WorkflowHubEvent>();
      let recovery = Promise.resolve();
      let stopped = false;
      const matches = (event: WorkflowHubEvent) =>
        isSameRun(event.projectId, run.projectId) && isSameRun(event.runId, run.runId);
      const apply = (event: WorkflowHubEvent) => {
        if (
          !matches(event) ||
          event.sequence <= lastSequence ||
          (event.eventId && seenIds.has(event.eventId))
        )
          return;
        pending.set(event.sequence, event);
        while (pending.has(lastSequence + 1)) {
          const next = pending.get(lastSequence + 1)!;
          pending.delete(next.sequence);
          lastSequence = next.sequence;
          if (next.eventId) seenIds.add(next.eventId);
          const entry = journalEntry(next);
          listener.onJournal?.([entry]);
          const activity: ActivityEvent | null = readActivityEvent(entry, run.runId);
          if (activity) listener.onEvent(activity);
        }
        if (pending.size > 0 && !pending.has(lastSequence + 1)) {
          recovery = recovery.then(async () => {
            try {
              await catchUp();
            } catch (error) {
              if (!signal.aborted)
                reportError(toAppError(error), { action: "aiWorkspace/recoverWorkflowHub" });
            }
          });
        }
      };
      const catchUp = async () => {
        for (;;) {
          const entries = await readJournal(run, lastSequence, signal);
          if (signal.aborted) return;
          const sorted = [...entries].sort((left, right) => left.sequence - right.sequence);
          sorted.forEach((entry) => {
            if (entry.sequence > lastSequence) {
              lastSequence = entry.sequence;
              listener.onJournal?.([entry]);
              const event = readActivityEvent(entry, run.runId);
              if (event) listener.onEvent(event);
            }
          });
          for (const [sequence, event] of pending)
            if (sequence <= lastSequence) pending.delete(sequence);
            else apply(event);
          if (entries.length < 500) break;
        }
      };
      const onEvent = (event: WorkflowHubEvent) => {
        if (matches(event)) apply(event);
      };
      connection.on("WorkflowEvent", onEvent);
      connection.onreconnected(() => {
        recovery = recovery.then(async () => {
          try {
            if (!signal.aborted) await connection.invoke("SubscribeRun", run.projectId, run.runId);
            await catchUp();
          } catch (error) {
            if (!signal.aborted)
              reportError(toAppError(error), { action: "aiWorkspace/recoverWorkflowHub" });
          }
        });
      });
      const cleanup = async () => {
        if (stopped) return;
        stopped = true;
        if (activeConnections.get(connectionKey) === connection)
          activeConnections.delete(connectionKey);
        stopSubscriptions.delete(connectionKey);
        signal.removeEventListener("abort", stop);
        connection.off("WorkflowEvent", onEvent);
        if (connection.state === "Connected") {
          try {
            await connection.invoke("UnsubscribeRun", run.projectId, run.runId);
          } catch {
            /* disconnect closes the server subscription */
          }
        }
        await connection.stop();
      };
      const stop = () => {
        void cleanup();
      };
      signal.addEventListener("abort", stop, { once: true });
      void finished.then(() => {
        void cleanup();
      });
      try {
        if (apiConfig.isMockApiEnabled && options.enabled !== true) return;
        listener.onNote("Connecting to workflow updates…");
        await connection.start();
        await connection.invoke("SubscribeRun", run.projectId, run.runId);
        activeConnections.set(connectionKey, connection);
        stopSubscriptions.set(connectionKey, stop);
        listener.onNote(null);
        while (!signal.aborted && !stopped) {
          try {
            await abortableSleep(1_000, signal);
          } catch {
            break;
          }
        }
      } catch (error) {
        if (!signal.aborted) {
          const message =
            error instanceof Error && error.message.trim()
              ? error.message
              : toAppError(error).message;
          listener.onNote(`Live updates are unavailable: ${message}`);
          reportError(toAppError(error), { action: "aiWorkspace/connectWorkflowHub" });
        }
      } finally {
        await cleanup();
      }
    },
  };
}
