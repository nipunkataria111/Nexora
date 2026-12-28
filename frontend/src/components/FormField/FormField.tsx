import { useId, type ReactNode } from "react";
import { Icon } from "../Icon";
import styles from "./FormField.module.scss";

export interface FormFieldControlProps {
  id: string;
  "aria-invalid": boolean | undefined;
  "aria-describedby": string | undefined;
  "aria-required": boolean | undefined;
}

interface FormFieldProps {
  label: string;
  isRequired?: boolean;
  helperText?: ReactNode;
  /** Muted note with a shield icon — used for security/privacy guidance. */
  securityNote?: ReactNode;
  errorMessage?: string;
  className?: string;
  children: (controlProps: FormFieldControlProps) => ReactNode;
}

export function FormField({
  label,
  isRequired = false,
  helperText,
  securityNote,
  errorMessage,
  className,
  children,
}: FormFieldProps) {
  const controlId = useId();
  const helperId = `${controlId}-helper`;
  const errorId = `${controlId}-error`;
  const describedByIds = [
    helperText ? helperId : null,
    securityNote ? `${controlId}-note` : null,
    errorMessage ? errorId : null,
  ].filter(Boolean);

  return (
    <div className={className}>
      <label htmlFor={controlId} className={styles.label}>
        {label}
        {isRequired && (
          <span className={styles.requiredMarker} aria-hidden="true">
            {" *"}
          </span>
        )}
      </label>
      {children({
        id: controlId,
        "aria-invalid": errorMessage ? true : undefined,
        "aria-describedby": describedByIds.length > 0 ? describedByIds.join(" ") : undefined,
        "aria-required": isRequired || undefined,
      })}
      {errorMessage && (
        <p id={errorId} className={styles.errorText} role="alert">
          {errorMessage}
        </p>
      )}
      {helperText && (
        <p id={helperId} className={styles.helperText}>
          {helperText}
        </p>
      )}
      {securityNote && (
        <p id={`${controlId}-note`} className={styles.securityNote}>
          <Icon name="shield" size="sm" className={styles.securityIcon} />
          <span>{securityNote}</span>
        </p>
      )}
    </div>
  );
}
