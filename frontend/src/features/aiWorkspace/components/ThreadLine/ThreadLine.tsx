import { joinClassNames } from "../../../../utils/joinClassNames";
import styles from "./ThreadLine.module.scss";

interface ThreadLineProps {
  /** `event` is a centred system note ("X completed. Starting Y."); `working` is the typing line under an agent's avatar column. */
  variant: "event" | "working";
  text: string;
}

/** A single muted line in the conversation. The working line is announced to assistive tech. */
export function ThreadLine({ variant, text }: ThreadLineProps) {
  return (
    <p
      className={joinClassNames(styles.line, styles[variant])}
      role={variant === "working" ? "status" : undefined}
    >
      {text}
    </p>
  );
}
