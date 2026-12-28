import {
  Children,
  isValidElement,
  useMemo,
  type ComponentPropsWithoutRef,
  type ReactElement,
  type ReactNode,
} from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { formatYamlBlocks } from "../../markdown/readableMarkdown";
import { CopyButton } from "../CopyButton/CopyButton";
import styles from "./MarkdownContent.module.scss";

interface MarkdownContentProps {
  markdown: string;
}

interface CodeElementProps {
  className?: string;
  children?: ReactNode;
}

const REMARK_PLUGINS = [remarkGfm];

/** Message headings sit below the page's own, so Markdown levels 1-6 map onto h3-h6. */
function createHeading(tagName: "h3" | "h4" | "h5" | "h6", className: string) {
  return function Heading({ children }: ComponentPropsWithoutRef<"h1">) {
    const HeadingTag = tagName;
    return <HeadingTag className={className}>{children}</HeadingTag>;
  };
}

function readCodeBlock(children: ReactNode): { language: string; code: string } {
  const codeElement = Children.toArray(children).find(
    (child): child is ReactElement<CodeElementProps> => isValidElement(child),
  );
  const language = /language-(\S+)/.exec(codeElement?.props.className ?? "")?.[1] ?? "";
  const code = Children.toArray(codeElement?.props.children).join("").replace(/\n$/, "");
  return { language, code };
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const { language, code } = readCodeBlock(children);

  return (
    <figure className={styles.codeBlock}>
      <figcaption className={styles.codeHeader}>
        <span className={styles.codeLanguage}>{language || "text"}</span>
        <CopyButton text={code} />
      </figcaption>
      <pre
        className={styles.codePre}
        // Scrollable content must be reachable by keyboard so long lines can be read.
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
        tabIndex={0}
      >
        <code>{code}</code>
      </pre>
    </figure>
  );
}

const MARKDOWN_COMPONENTS: Components = {
  h1: createHeading("h3", styles.heading1),
  h2: createHeading("h4", styles.heading2),
  h3: createHeading("h5", styles.heading3),
  h4: createHeading("h6", styles.heading4),
  h5: createHeading("h6", styles.heading4),
  h6: createHeading("h6", styles.heading4),
  // Model output is untrusted: links open away from the app and cannot reach back into it.
  a: ({ href, children }) => (
    <a href={href} className={styles.link} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  ),
  // Images would be fetched from whatever address the output names; show what they describe.
  img: ({ alt }) => (alt ? <span className={styles.imageAlt}>{alt}</span> : null),
  code: ({ children }) => <code className={styles.inlineCode}>{children}</code>,
  pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
  table: ({ children }) => (
    <div
      className={styles.tableScroll}
      role="region"
      aria-label="Table"
      // A wide table scrolls sideways, so it must be reachable by keyboard.
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0}
    >
      <table className={styles.table}>{children}</table>
    </div>
  ),
};

/**
 * Renders Markdown as React elements. Raw HTML in the text is never turned into elements, links
 * are limited to safe protocols by the renderer, and nothing is injected as HTML.
 */
export function MarkdownContent({ markdown }: MarkdownContentProps) {
  // YAML an agent wrote as code reads as labelled lists.
  const readable = useMemo(() => formatYamlBlocks(markdown), [markdown]);
  return (
    <div className={styles.markdown}>
      <ReactMarkdown remarkPlugins={REMARK_PLUGINS} components={MARKDOWN_COMPONENTS}>
        {readable}
      </ReactMarkdown>
    </div>
  );
}
