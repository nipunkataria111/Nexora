import { useMemo, useRef, type UIEvent } from "react";
import { joinClassNames } from "../../../utils/joinClassNames";
import { classifySkillMarkdownLines } from "../markdown/skillMarkdown";
import styles from "./SkillCodeEditor.module.scss";

interface SkillCodeEditorProps {
  fileName: string;
  value: string;
  /** Omit to render the file read-only (still selectable and scrollable). */
  onChange?: (nextValue: string) => void;
}

/**
 * Plain <textarea> layered over a syntax-coloured mirror. The textarea keeps native editing,
 * selection and accessibility; the mirror only paints colours and stays scroll-synced.
 */
export function SkillCodeEditor({ fileName, value, onChange }: SkillCodeEditorProps) {
  const isReadOnly = !onChange;
  const highlightRef = useRef<HTMLPreElement>(null);
  const gutterRef = useRef<HTMLDivElement>(null);
  const lines = value.split(/\r?\n/);
  const lineKinds = useMemo(() => classifySkillMarkdownLines(value), [value]);

  function syncScroll(event: UIEvent<HTMLTextAreaElement>) {
    const { scrollTop, scrollLeft } = event.currentTarget;
    if (highlightRef.current) {
      highlightRef.current.scrollTop = scrollTop;
      highlightRef.current.scrollLeft = scrollLeft;
    }
    if (gutterRef.current) gutterRef.current.scrollTop = scrollTop;
  }

  return (
    <div className={styles.editor}>
      <div ref={gutterRef} className={styles.gutter} aria-hidden="true">
        {lines.map((_, lineIndex) => (
          // Line numbers are positional by definition.
          <span key={lineIndex} className={styles.lineNumber}>
            {lineIndex + 1}
          </span>
        ))}
      </div>
      <div className={styles.codeArea}>
        <pre ref={highlightRef} className={styles.highlight} aria-hidden="true">
          {lines.map((line, lineIndex) => (
            <span
              key={lineIndex}
              className={joinClassNames(styles.line, styles[lineKinds[lineIndex]])}
            >
              {line || " "}
              {"\n"}
            </span>
          ))}
        </pre>
        <textarea
          className={styles.input}
          value={value}
          spellCheck={false}
          autoCapitalize="off"
          autoComplete="off"
          readOnly={isReadOnly}
          aria-label={isReadOnly ? `${fileName} (read-only)` : `Edit ${fileName}`}
          onChange={(event) => onChange?.(event.target.value)}
          onScroll={syncScroll}
        />
      </div>
    </div>
  );
}
