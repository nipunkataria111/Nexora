import type { ReactNode } from "react";
import { Icon, type IconName } from "../Icon";
import styles from "./SummaryCard.module.scss";

interface SummaryCardProps {
  icon: IconName;
  title: string;
  subtitle?: string;
  /** Right-aligned content such as a "Default" badge. */
  trailing?: ReactNode;
}

/** Muted row with an icon tile, a title and optional subtitle (e.g. an LLM model summary). */
export function SummaryCard({ icon, title, subtitle, trailing }: SummaryCardProps) {
  return (
    <div className={styles.card}>
      <span className={styles.iconTile}>
        <Icon name={icon} size="lg" />
      </span>
      <div className={styles.text}>
        <p className={styles.title}>{title}</p>
        {subtitle && <p className={styles.subtitle}>{subtitle}</p>}
      </div>
      {trailing}
    </div>
  );
}
