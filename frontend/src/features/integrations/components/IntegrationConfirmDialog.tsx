import { useState } from "react";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { useRejectionToast } from "../hooks/useRejectionToast";
import { disconnect, disconnectAccount, removeIntegration } from "../store/integrationsSlice";
import type { Integration } from "../types";

type ConfirmedAction = "delete" | "disconnect" | "disconnectAccount";

interface IntegrationConfirmDialogProps {
  action: ConfirmedAction;
  integration: Integration;
  onClose: () => void;
  onDeleted: () => void;
}

const WORDING: Record<
  ConfirmedAction,
  { title: string; confirm: string; done: string; explain: (name: string) => string }
> = {
  delete: {
    title: "Delete integration?",
    confirm: "Delete",
    done: "deleted",
    explain: (name) =>
      `${name}, its tools and every user's credential for it will be removed. Run history is kept. Tools that agents still use must be removed from them first.`,
  },
  disconnect: {
    title: "Disconnect integration?",
    confirm: "Disconnect",
    done: "disconnected",
    explain: (name) =>
      `Every user's credential for ${name} is destroyed and its tools are deactivated. A token can't be revoked at the provider from here: revoke it there too.`,
  },
  disconnectAccount: {
    title: "Disconnect your account?",
    confirm: "Disconnect",
    done: "no longer uses your account",
    explain: (name) =>
      `Your credential for ${name} is destroyed; other users keep theirs. Runs you start can't use its tools until you connect again. A token can't be revoked at the provider from here: revoke it there too.`,
  },
};

export function IntegrationConfirmDialog({
  action,
  integration,
  onClose,
  onDeleted,
}: IntegrationConfirmDialogProps) {
  const dispatch = useAppDispatch();
  const showRejection = useRejectionToast();
  const [isConfirming, setIsConfirming] = useState(false);
  const wording = WORDING[action];

  async function confirm() {
    setIsConfirming(true);
    try {
      if (action === "delete") {
        await dispatch(removeIntegration(integration.id)).unwrap();
        onDeleted();
      } else if (action === "disconnect") {
        await dispatch(disconnect(integration.id)).unwrap();
      } else {
        await dispatch(disconnectAccount(integration.id)).unwrap();
      }
      dispatch(toastShown(`${integration.name} ${wording.done}.`, "success"));
      onClose();
    } catch (rejection) {
      showRejection(rejection);
      setIsConfirming(false);
    }
  }

  return (
    <ConfirmDialog
      title={wording.title}
      message={wording.explain(integration.name)}
      confirmLabel={wording.confirm}
      cancelLabel="Cancel"
      closeLabel="Close"
      isConfirming={isConfirming}
      onConfirm={() => void confirm()}
      onCancel={onClose}
    />
  );
}
