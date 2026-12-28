import { Icon } from "../../../../components/Icon";
import styles from "./UserBubble.module.scss";

interface UserBubbleProps {
  text: string;
  fileNames: readonly string[];
}

/** What the person sent: a blue bubble with the text and a chip for each attached file. */
export function UserBubble({ text, fileNames }: UserBubbleProps) {
  return (
    <article className={styles.row} aria-label="You">
      <div className={styles.bubble}>
        {text && <p className={styles.text}>{text}</p>}
        {fileNames.length > 0 && (
          <ul className={styles.files} aria-label="Attached files">
            {fileNames.map((fileName, fileIndex) => (
              // A message's files are fixed once sent; the same name can repeat.
              <li key={`${fileIndex}-${fileName}`} className={styles.file}>
                <Icon name="file-attachment" size="2xs" />
                <span className={styles.fileName}>{fileName}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </article>
  );
}
