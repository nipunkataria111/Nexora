import { useState, type InputHTMLAttributes } from "react";
import { IconButton } from "../IconButton";
import { TextInput } from "../TextInput";
import styles from "./PasswordInput.module.scss";

interface PasswordInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type"> {
  revealLabel: string;
  concealLabel: string;
}

export function PasswordInput({ revealLabel, concealLabel, ...inputProps }: PasswordInputProps) {
  const [isRevealed, setIsRevealed] = useState(false);

  return (
    <div className={styles.wrapper}>
      <TextInput
        type={isRevealed ? "text" : "password"}
        autoComplete="off"
        spellCheck={false}
        className={styles.input}
        {...inputProps}
      />
      <IconButton
        icon="eye-input"
        iconSize="lg"
        variant="inline"
        label={isRevealed ? concealLabel : revealLabel}
        aria-pressed={isRevealed}
        className={styles.toggle}
        onClick={() => setIsRevealed((wasRevealed) => !wasRevealed)}
      />
    </div>
  );
}
