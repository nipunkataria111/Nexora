import type { ButtonHTMLAttributes, ReactNode, Ref } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import { Icon, type IconName } from "../Icon";
import styles from "./Button.module.scss";

export type ButtonVariant = "primary" | "secondary" | "danger" | "ghost";
export type ButtonSize = "md" | "sm";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  leadingIcon?: IconName;
  isLoading?: boolean;
  ref?: Ref<HTMLButtonElement>;
  children: ReactNode;
}

export function Button({
  variant = "secondary",
  size = "md",
  leadingIcon,
  isLoading = false,
  disabled,
  type = "button",
  className,
  children,
  ...buttonProps
}: ButtonProps) {
  return (
    <button
      type={type}
      className={joinClassNames(styles.button, styles[variant], styles[`size-${size}`], className)}
      disabled={disabled || isLoading}
      aria-busy={isLoading || undefined}
      {...buttonProps}
    >
      {leadingIcon && <Icon name={leadingIcon} size={size === "sm" ? "md" : "lg"} />}
      {children}
    </button>
  );
}
