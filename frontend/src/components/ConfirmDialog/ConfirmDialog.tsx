import type { ReactNode } from "react";
import { Button } from "../Button";
import { Modal } from "../Modal";
import styles from "./ConfirmDialog.module.scss";

interface ConfirmDialogProps {
  title: string;
  message: ReactNode;
  confirmLabel: string;
  cancelLabel: string;
  closeLabel: string;
  isConfirming?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** Generic confirmation for destructive actions — never use `window.confirm`. */
export function ConfirmDialog({
  title,
  message,
  confirmLabel,
  cancelLabel,
  closeLabel,
  isConfirming = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  return (
    <Modal
      title={title}
      closeLabel={closeLabel}
      onClose={onCancel}
      footerStart={
        <Button variant="secondary" onClick={onCancel} disabled={isConfirming}>
          {cancelLabel}
        </Button>
      }
      footerEnd={
        <Button
          variant="danger"
          leadingIcon="trash-danger"
          onClick={onConfirm}
          isLoading={isConfirming}
        >
          {confirmLabel}
        </Button>
      }
    >
      <p className={styles.message}>{message}</p>
    </Modal>
  );
}
