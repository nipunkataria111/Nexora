import { Icon } from "../../../../components/Icon";
import { IconButton } from "../../../../components/IconButton";
import { formatFileSize, isImageAttachment } from "../../attachmentRules";
import type { ChatAttachment } from "../../types";
import styles from "./FileAttachment.module.scss";

interface FileAttachmentProps {
  attachment: ChatAttachment;
  /** Present while the file is still in the composer; sent files cannot be removed. */
  onRemove?: () => void;
}

/** A file chip with a thumbnail or file icon, its name and size, and a preview link when the browser can show it. */
export function FileAttachment({ attachment, onRemove }: FileAttachmentProps) {
  return (
    <span className={styles.chip}>
      {isImageAttachment(attachment) ? (
        <img src={attachment.previewUrl ?? undefined} alt="" className={styles.thumbnail} />
      ) : (
        <span className={styles.fileIcon} aria-hidden="true">
          <Icon name="file" size="lg" />
        </span>
      )}
      <span className={styles.text}>
        {attachment.previewUrl ? (
          <a
            href={attachment.previewUrl}
            target="_blank"
            rel="noopener noreferrer"
            className={styles.name}
            title={`Preview ${attachment.name}`}
          >
            {attachment.name}
          </a>
        ) : (
          <span className={styles.name}>{attachment.name}</span>
        )}
        <span className={styles.size}>{formatFileSize(attachment.sizeBytes)}</span>
      </span>
      {onRemove && (
        <IconButton
          icon="close"
          iconSize="xs"
          variant="compact"
          label={`Remove ${attachment.name}`}
          onClick={onRemove}
        />
      )}
    </span>
  );
}
