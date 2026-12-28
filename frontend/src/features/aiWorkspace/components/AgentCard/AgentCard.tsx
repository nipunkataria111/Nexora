import type { ReactNode } from "react";
import { Icon } from "../../../../components/Icon";
import { joinClassNames } from "../../../../utils/joinClassNames";
import type { AgentCardData } from "../../thread/threadTypes";
import { QuestionText } from "../QuestionText/QuestionText";
import styles from "./AgentCard.module.scss";

interface AgentCardProps {
  card: AgentCardData;
  /** Content below the text, e.g. the answer box of a question. */
  children?: ReactNode;
  /** Beside the avatar only: the children bring their own card (e.g. a workflow's output). */
  bare?: boolean;
}

/** One message from the assistant or an agent: avatar, a bordered card, and any note, quote or form. */
export function AgentCard({ card, children, bare = false }: AgentCardProps) {
  if (bare) {
    return (
      <div className={styles.row}>
        <span className={styles.avatar} aria-hidden="true">
          <Icon name="bot" size="md" />
        </span>
        <div className={styles.bare}>{children}</div>
      </div>
    );
  }

  return (
    <div className={styles.row}>
      <span className={styles.avatar} aria-hidden="true">
        <Icon name="bot" size="md" />
      </span>
      <article
        className={joinClassNames(styles.card, card.needsInput && styles.needsInput)}
        aria-label={card.label}
      >
        <div className={styles.header}>
          <span className={styles.label}>{card.label}</span>
          {card.needsInput && (
            <>
              <span className={styles.separator} aria-hidden="true">
                ·
              </span>
              <span className={styles.flag}>
                <Icon name="status-needs-input" size="xs" />
                {card.flagLabel ?? "Needs Input"}
              </span>
            </>
          )}
        </div>
        {card.paragraphs.map((paragraph, paragraphIndex) =>
          // Paragraphs are static text of one message and never reorder.
          card.isQuestion ? (
            <div
              key={`${paragraphIndex}-${paragraph.slice(0, 24)}`}
              className={joinClassNames(styles.paragraph, styles.question)}
            >
              <QuestionText text={paragraph} />
            </div>
          ) : (
            <p
              key={`${paragraphIndex}-${paragraph.slice(0, 24)}`}
              className={joinClassNames(styles.paragraph, card.tone === "error" && styles.error)}
            >
              {paragraph}
            </p>
          ),
        )}
        {card.note && <p className={styles.note}>{card.note}</p>}
        {card.quote && <p className={styles.quote}>{card.quote}</p>}
        {card.footnote && <p className={styles.footnote}>{card.footnote}</p>}
        {children}
      </article>
    </div>
  );
}
