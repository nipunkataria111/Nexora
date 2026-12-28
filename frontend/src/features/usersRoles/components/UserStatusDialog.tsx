import { useState } from "react";
import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { Modal } from "../../../components/Modal";
import { TextArea } from "../../../components/TextArea";
import type { ApplicationUserRecord } from "../types";
import { describeUser } from "../usersRolesLabels";
import styles from "./UserStatusDialog.module.scss";

interface UserStatusDialogProps {
  user: ApplicationUserRecord;
  kind: "reject" | "disable";
  isConfirming: boolean;
  onConfirm: (reason: string) => void;
  onCancel: () => void;
}

const COPY = {
  reject: {
    title: "Reject user?",
    consequence: (name: string) =>
      `${name} will not be able to use Nexus until an administrator approves them again.`,
    confirmLabel: "Reject user",
  },
  disable: {
    title: "Disable user?",
    consequence: (name: string) =>
      `${name} will lose access to Nexus straight away, until an administrator enables them again. Their projects and roles are kept.`,
    confirmLabel: "Disable user",
  },
} as const;

/** Confirms taking a user's access away, and lets the administrator say why (optional). */
export function UserStatusDialog({
  user,
  kind,
  isConfirming,
  onConfirm,
  onCancel,
}: UserStatusDialogProps) {
  const [reason, setReason] = useState("");
  const copy = COPY[kind];

  return (
    <Modal
      title={copy.title}
      closeLabel="Close"
      onClose={onCancel}
      footerStart={
        <Button variant="secondary" onClick={onCancel} disabled={isConfirming}>
          Cancel
        </Button>
      }
      footerEnd={
        <Button variant="danger" isLoading={isConfirming} onClick={() => onConfirm(reason)}>
          {copy.confirmLabel}
        </Button>
      }
    >
      <div className={styles.body}>
        <p className={styles.message}>{copy.consequence(describeUser(user))}</p>
        <FormField label="Reason (optional)" helperText="Shown to administrators with the account.">
          {(controlProps) => (
            <TextArea
              {...controlProps}
              rows={3}
              value={reason}
              disabled={isConfirming}
              onChange={(event) => setReason(event.target.value)}
            />
          )}
        </FormField>
      </div>
    </Modal>
  );
}
