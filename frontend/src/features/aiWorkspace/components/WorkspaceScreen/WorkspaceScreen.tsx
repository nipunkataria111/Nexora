import { useRef, type ReactNode } from "react";
import { Button } from "../../../../components/Button";
import { useStickToLatest } from "../../hooks/useStickToLatest";
import type { ThreadItem } from "../../thread/threadTypes";
import { COMPOSER_HINT, PAGE_TITLE } from "../../thread/workspaceCopy";
import { ChatComposer, type ChatComposerProps } from "../ChatComposer/ChatComposer";
import { ChatThread, type ChatThreadHandlers } from "../ChatThread/ChatThread";
import styles from "./WorkspaceScreen.module.scss";

export interface WorkspaceScreenProps {
  thread: readonly ThreadItem[];
  /** A request is in flight (the composer shows it); `isStarting` is the wait before the run exists. */
  isBusy: boolean;
  isStarting: boolean;
  composer: ChatComposerProps;
  threadHandlers: ChatThreadHandlers;
  /** Clears the conversation to start another. */
  onRestart: () => void;
  /** The restart action's label; "New chat" unless a scenario needs the design's own wording. */
  restartLabel?: string;
  /** Dialogs owned by the container (logs, cancel confirmation, requirement editor). */
  dialogs: ReactNode;
  /** Only simulated development scenarios set these; production passes neither. */
  summaryFootnote?: string | null;
  prototypeControls?: ReactNode;
}

/**
 * The AI Workspace once a message is sent: one full-width conversation column, the thread (each
 * run a collapsible card under its message, with its own logs and cancel actions) and the
 * composer docked below it. It only renders what it is given, so any thread or scenario can be shown.
 */
export function WorkspaceScreen({
  thread,
  isBusy,
  isStarting,
  composer,
  threadHandlers,
  onRestart,
  restartLabel = "New chat",
  dialogs,
  summaryFootnote,
  prototypeControls,
}: WorkspaceScreenProps) {
  const scrollerRef = useRef<HTMLDivElement>(null);

  const latestItem = thread.at(-1);
  // A run's card grows as its steps report, so the card's own size is part of what moves the thread.
  const executionItem = [...thread].reverse().find((item) => item.kind === "execution");
  useStickToLatest(
    scrollerRef,
    `${thread.length}|${latestItem?.id ?? ""}|${isStarting}|${
      executionItem?.kind === "execution"
        ? `${executionItem.events.length}|${executionItem.run.completedCount}|${executionItem.run.phase}`
        : ""
    }`,
    latestItem?.kind === "user",
  );

  return (
    <div className={styles.workspace}>
      <div className={styles.conversation}>
        <div ref={scrollerRef} className={styles.scroller}>
          <div className={styles.content}>
            <h1 className={styles.pageTitle}>{PAGE_TITLE}</h1>
            <div className={styles.toolbar}>
              {summaryFootnote && <p className={styles.footnote}>{summaryFootnote}</p>}
              <Button variant="ghost" size="sm" leadingIcon="rotate-ccw" onClick={onRestart}>
                {restartLabel}
              </Button>
            </div>
            {prototypeControls}

            <ChatThread items={thread} isBusy={isBusy} {...threadHandlers} />
          </div>
        </div>

        <div className={styles.dock}>
          <div className={styles.dockContent}>
            <ChatComposer {...composer} />
            <p className={styles.hint}>{COMPOSER_HINT}</p>
          </div>
        </div>
      </div>
      {dialogs}
    </div>
  );
}
