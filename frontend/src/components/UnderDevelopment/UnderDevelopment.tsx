import styles from "./UnderDevelopment.module.scss";

interface UnderDevelopmentProps {
  message: string;
}

export function UnderDevelopment({ message }: UnderDevelopmentProps) {
  return (
    <section className={styles.card} aria-live="polite">
      <p className={styles.message}>{message}</p>
    </section>
  );
}
