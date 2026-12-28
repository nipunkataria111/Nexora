import type { Scheduler } from "../features/aiWorkspace/services/mockExecutionEngine";

interface ScheduledTask {
  task: () => void;
  delayMs: number;
  isCancelled: boolean;
}

/** A scheduler whose tasks only run when the test says so, making simulated runs step-by-step. */
export function createManualScheduler() {
  const scheduledTasks: ScheduledTask[] = [];

  const scheduler: Scheduler = (task, delayMs) => {
    const scheduledTask: ScheduledTask = { task, delayMs, isCancelled: false };
    scheduledTasks.push(scheduledTask);
    return () => {
      scheduledTask.isCancelled = true;
    };
  };

  function pendingTasks() {
    return scheduledTasks.filter((scheduledTask) => !scheduledTask.isCancelled);
  }

  /** Runs the oldest pending task. Returns its delay, or null when nothing was pending. */
  function runNext(): number | null {
    const nextTask = pendingTasks()[0];
    if (!nextTask) return null;
    scheduledTasks.splice(scheduledTasks.indexOf(nextTask), 1);
    nextTask.task();
    return nextTask.delayMs;
  }

  /** Runs tasks (including ones they schedule) until none are left. */
  function runAll() {
    while (runNext() !== null) {
      // Each call may schedule the next step, so keep going until the queue is empty.
    }
  }

  return {
    scheduler,
    runNext,
    runAll,
    pendingCount: () => pendingTasks().length,
    reset: () => {
      scheduledTasks.length = 0;
    },
  };
}
