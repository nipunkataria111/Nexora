import { useMemo } from "react";
import { parseInline, parseOutputMarkdown, type OutputBlock } from "../../markdown/outputMarkdown";
import styles from "./OutputMarkdown.module.scss";

function Inline({ text }: { text: string }) {
  return (
    <>
      {parseInline(text).map((part, index) => {
        // Parts come from one static string in order, so the index is a stable key.
        const key = `${part.kind}-${index}`;
        switch (part.kind) {
          case "strong":
            return <strong key={key}>{part.text}</strong>;
          case "emphasis":
            return <em key={key}>{part.text}</em>;
          case "code":
            return <code key={key}>{part.text}</code>;
          default:
            return <span key={key}>{part.text}</span>;
        }
      })}
    </>
  );
}

function renderBlock(block: OutputBlock, index: number) {
  const key = `${block.kind}-${index}`;
  switch (block.kind) {
    case "heading": {
      const Heading = (["h3", "h4", "h5", "h6"] as const)[block.level - 1];
      return (
        <Heading key={key} className={styles.heading}>
          <Inline text={block.text} />
        </Heading>
      );
    }
    case "paragraph":
      return (
        <p key={key}>
          <Inline text={block.text} />
        </p>
      );
    case "list": {
      const List = block.ordered ? "ol" : "ul";
      return (
        <List key={key} className={styles.list}>
          {block.items.map((item, itemIndex) => (
            <li key={`${key}-${itemIndex}`} className={styles[`depth${item.depth}`]}>
              <Inline text={item.text} />
            </li>
          ))}
        </List>
      );
    }
    case "table":
      return (
        <div key={key} className={styles.tableWrapper}>
          <table>
            <thead>
              <tr>
                {block.header.map((cell, cellIndex) => (
                  <th key={`${key}-h${cellIndex}`} scope="col">
                    <Inline text={cell} />
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.rows.map((row, rowIndex) => (
                <tr key={`${key}-r${rowIndex}`}>
                  {row.map((cell, cellIndex) => (
                    <td key={`${key}-r${rowIndex}-${cellIndex}`}>
                      <Inline text={cell} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    case "code":
      return (
        <pre key={key} className={styles.code}>
          {block.text}
        </pre>
      );
    case "rule":
      return <hr key={key} />;
  }
}

/** An agent's markdown answer, rendered as React elements (never as injected HTML). */
export function OutputMarkdown({ content }: { content: string }) {
  const blocks = useMemo(() => parseOutputMarkdown(content), [content]);
  return <div className={styles.markdown}>{blocks.map(renderBlock)}</div>;
}
