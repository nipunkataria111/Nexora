import type { TextareaHTMLAttributes } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import styles from "./TextArea.module.scss";

type TextAreaProps = TextareaHTMLAttributes<HTMLTextAreaElement>;

export function TextArea({ className, rows = 2, ...textAreaProps }: TextAreaProps) {
  return (
    <textarea
      rows={rows}
      className={joinClassNames(styles.textArea, className)}
      {...textAreaProps}
    />
  );
}
