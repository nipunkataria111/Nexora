import type { ReactNode } from "react";
import { Icon } from "../../../../components/Icon";
import { COMPOSER_HINT, PAGE_TITLE } from "../../thread/workspaceCopy";
import { ChatComposer, type ChatComposerProps } from "../ChatComposer/ChatComposer";
import styles from "./WorkspaceLanding.module.scss";

interface WorkspaceLandingProps {
  greeting: string;
  invitation: string;
  composer: ChatComposerProps;
  /** Under the composer: why there is no workflow to choose, when there is none. */
  notice: ReactNode;
}

/** The AI Workspace before anything is sent: a centred greeting and chat box with the workflow selector. */
export function WorkspaceLanding({
  greeting,
  invitation,
  composer,
  notice,
}: WorkspaceLandingProps) {
  return (
    <div className={styles.layout}>
      <h1 className={styles.pageTitle}>{PAGE_TITLE}</h1>
      <div className={styles.intro}>
        <span className={styles.logo} aria-hidden="true">
          <Icon name="nav-ai-workspace" size="2xl" />
        </span>
        <h2 className={styles.greeting}>{greeting}</h2>
        <p className={styles.invitation}>{invitation}</p>
      </div>
      <div className={styles.dock}>
        <ChatComposer {...composer} />
        {notice}
        <p className={styles.hint}>{COMPOSER_HINT}</p>
      </div>
    </div>
  );
}
