import { Button, type ButtonVariant } from "../../../../components/Button";
import { useCopyToClipboard, type CopyStatus } from "../../hooks/useCopyToClipboard";
import styles from "./CopyButton.module.scss";

interface CopyButtonProps {
  text: string;
  variant?: ButtonVariant;
}

const BUTTON_LABELS: Readonly<Record<CopyStatus, string>> = {
  idle: "Copy",
  copied: "Copied",
  failed: "Copy failed",
};

const ANNOUNCEMENTS: Readonly<Record<CopyStatus, string>> = {
  idle: "",
  copied: "Copied to clipboard.",
  failed: "Couldn't copy to the clipboard.",
};

/** Copies `text` to the clipboard and confirms it on the button and to assistive technology. */
export function CopyButton({ text, variant = "ghost" }: CopyButtonProps) {
  const { status, copy } = useCopyToClipboard();

  return (
    <>
      <Button
        size="sm"
        variant={variant}
        leadingIcon={status === "copied" ? "check" : "copy"}
        onClick={() => void copy(text)}
      >
        {BUTTON_LABELS[status]}
      </Button>
      <span className={styles.announcement} role="status">
        {ANNOUNCEMENTS[status]}
      </span>
    </>
  );
}
