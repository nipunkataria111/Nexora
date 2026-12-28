import { joinClassNames } from "../../utils/joinClassNames";
import styles from "./Icon.module.scss";

// TODO(design): arrow-right, chevron-down, file, layout-grid, lock, rocket, search and upload are
// interim stand-ins drawn to match the Figma stroke style; replace them with Figma exports.
export const ICON_NAMES = [
  "alert-triangle",
  "archive",
  "arrow-forward",
  "arrow-left",
  "arrow-right",
  "attach",
  "book-open",
  "bot",
  "breadcrumb-chevron",
  "check",
  "check-circle",
  "chevron-down",
  "chevron-right",
  "chip",
  "clock",
  "close",
  "copy",
  "corner-down-right",
  "download",
  "edit",
  "external-link",
  "eye",
  "eye-input",
  "file",
  "file-attachment",
  "flask",
  "folder",
  "inbox",
  "info",
  "layout-grid",
  "loader",
  "lock",
  "logo-mark",
  "nav-agents",
  "nav-ai-workspace",
  "nav-general-settings",
  "nav-history",
  "nav-integrations",
  "nav-knowledge",
  "nav-llm-configuration",
  "nav-project-configuration",
  "nav-projects",
  "nav-security",
  "nav-skill-library",
  "nav-users-roles",
  "nav-workflows",
  "node-agent",
  "node-approval",
  "node-condition",
  "node-end",
  "node-integration",
  "node-tool",
  "node-trigger",
  "paperclip",
  "pause",
  "pencil",
  "pencil-inverse",
  "play",
  "plug",
  "plus",
  "power",
  "rocket",
  "rotate-ccw",
  "save",
  "search",
  "search-field",
  "select-chevron",
  "send",
  "shield",
  "shield-check",
  "sidebar-collapse",
  "sliders",
  "status-completed",
  "status-needs-input",
  "status-queued",
  "status-running",
  "target",
  "trash",
  "trash-danger",
  "undo",
  "upload",
  "user-check",
] as const;

export type IconName = (typeof ICON_NAMES)[number];

export type IconSize = "2xs" | "xs" | "sm" | "md" | "md-plus" | "lg" | "xl" | "2xl" | "3xl";

interface IconProps {
  name: IconName;
  size?: IconSize;
  className?: string;
}

/**
 * Renders a design asset as a CSS mask so it inherits `currentColor`
 * (e.g. nav icons turn blue on the active item) without editing the SVG.
 * Always decorative — the owning control provides the accessible name.
 */
export function Icon({ name, size = "lg", className }: IconProps) {
  return (
    <span
      aria-hidden="true"
      data-icon={name}
      className={joinClassNames(styles.icon, styles[name], styles[`size-${size}`], className)}
    />
  );
}
