import { Badge } from "../../../components/Badge";
import { describeAnnotation } from "../integrationLabels";
import type { ToolDefinitionVersion } from "../types";
import styles from "./ToolDefinitionPreview.module.scss";

interface ToolDefinitionPreviewProps {
  title: string;
  definition: ToolDefinitionVersion;
}

function SchemaBlock({ label, schema }: { label: string; schema: Record<string, unknown> }) {
  return (
    <figure className={styles.schema}>
      <figcaption className={styles.term}>{label}</figcaption>
      {/* focusable so a long schema can be scrolled with the keyboard */}
      {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex */}
      <pre className={styles.code} tabIndex={0} aria-label={label}>
        {JSON.stringify(schema, null, 2)}
      </pre>
    </figure>
  );
}

/** Everything of a definition, as the server wrote it: shown as text, never as markup. */
export function ToolDefinitionPreview({ title, definition }: ToolDefinitionPreviewProps) {
  const claims = Object.entries(definition.annotations);
  return (
    <section className={styles.definition} aria-label={title}>
      <h3 className={styles.title}>{title}</h3>
      <p className={styles.term}>Description</p>
      <p className={styles.description}>{definition.description || "None given."}</p>
      <p className={styles.term}>Claimed by the server</p>
      {claims.length === 0 ? (
        <p className={styles.description}>Nothing.</p>
      ) : (
        <div className={styles.claims}>
          {claims.map(([claim, isTrue]) => (
            <Badge key={claim} tone="neutral">
              {describeAnnotation(claim, isTrue)}
            </Badge>
          ))}
        </div>
      )}
      <SchemaBlock
        label={`Input schema of ${title.toLowerCase()}`}
        schema={definition.inputSchema}
      />
      {definition.outputSchema && (
        <SchemaBlock
          label={`Output schema of ${title.toLowerCase()}`}
          schema={definition.outputSchema}
        />
      )}
    </section>
  );
}
