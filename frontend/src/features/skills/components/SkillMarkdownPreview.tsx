import { useMemo } from "react";
import { parseSkillMarkdown, type MarkdownBlock } from "../markdown/skillMarkdown";
import { SkillFrontMatterCard } from "./SkillFrontMatterCard";
import styles from "./SkillMarkdownPreview.module.scss";

function renderBlock(block: MarkdownBlock, blockIndex: number) {
  // Blocks are derived from static document order and re-parsed as a whole, so the index is stable.
  const blockKey = `${block.kind}-${blockIndex}`;
  switch (block.kind) {
    case "heading": {
      const HeadingTag = block.level === 1 ? "h3" : block.level === 2 ? "h4" : "h5";
      return (
        <HeadingTag key={blockKey} className={styles[`heading${block.level}`]}>
          {block.text}
        </HeadingTag>
      );
    }
    case "paragraph":
      return (
        <p key={blockKey} className={styles.paragraph}>
          {block.text}
        </p>
      );
    case "list":
      return (
        <ul key={blockKey} className={styles.list}>
          {block.items.map((listItem, itemIndex) => (
            <li key={`${blockKey}-${itemIndex}`}>{listItem}</li>
          ))}
        </ul>
      );
    case "code":
      return (
        <pre key={blockKey} className={styles.code}>
          {block.text}
        </pre>
      );
  }
}

interface SkillMarkdownPreviewProps {
  content: string;
  /** Show the "Skill metadata (front matter)" card above the body. */
  showFrontMatter?: boolean;
}

/** Renders a SKILL.md as React elements — markdown is never injected as HTML. */
export function SkillMarkdownPreview({
  content,
  showFrontMatter = true,
}: SkillMarkdownPreviewProps) {
  const parsed = useMemo(() => parseSkillMarkdown(content), [content]);

  return (
    <div className={styles.preview}>
      {showFrontMatter && <SkillFrontMatterCard entries={parsed.frontMatter} />}
      {parsed.blocks.map(renderBlock)}
    </div>
  );
}
