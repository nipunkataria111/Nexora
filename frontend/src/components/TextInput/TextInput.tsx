import type { ComponentPropsWithRef } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import styles from "./TextInput.module.scss";

type TextInputProps = ComponentPropsWithRef<"input">;

export function TextInput({ className, type = "text", ...inputProps }: TextInputProps) {
  return <input type={type} className={joinClassNames(styles.input, className)} {...inputProps} />;
}
