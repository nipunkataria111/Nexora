import type { ButtonHTMLAttributes } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import { Icon, type IconName, type IconSize } from "../Icon";
import styles from "./IconButton.module.scss";

type IconButtonVariant = "table-action" | "compact" | "dismiss" | "inline";

interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "children"> {
  icon: IconName;
  /** Required: icon-only buttons need an accessible name. */
  label: string;
  iconSize?: IconSize;
  variant?: IconButtonVariant;
}

export function IconButton({
  icon,
  label,
  iconSize = "md",
  variant = "table-action",
  type = "button",
  className,
  ...buttonProps
}: IconButtonProps) {
  return (
    <button
      type={type}
      aria-label={label}
      title={label}
      className={joinClassNames(styles.iconButton, styles[variant], className)}
      {...buttonProps}
    >
      <Icon name={icon} size={iconSize} />
    </button>
  );
}
