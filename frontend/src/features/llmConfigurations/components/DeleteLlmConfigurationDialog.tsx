import { useState } from "react";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { describeConfiguration } from "../llmConfigurationLabels";
import { removeLlmConfiguration } from "../store/llmConfigurationsSlice";

interface DeleteLlmConfigurationDialogProps {
  configurationId: string;
  onCancel: () => void;
  onDeleted: (configurationId: string) => void;
}

export function DeleteLlmConfigurationDialog({
  configurationId,
  onCancel,
  onDeleted,
}: DeleteLlmConfigurationDialogProps) {
  const dispatch = useAppDispatch();
  const [isDeleting, setIsDeleting] = useState(false);
  const configuration = useAppSelector((state) =>
    state.llmConfigurations.summaries.find((summary) => summary.id === configurationId),
  );
  const configurationName = configuration
    ? describeConfiguration(configuration)
    : "this configuration";

  async function handleConfirm() {
    setIsDeleting(true);
    try {
      await dispatch(removeLlmConfiguration(configurationId)).unwrap();
      dispatch(toastShown(`${configurationName} was deleted.`, "success"));
      onDeleted(configurationId);
    } catch (rejection) {
      const deleteError = rejection as SerializedAppError;
      if (deleteError.code !== "UNAUTHORIZED") dispatch(toastShown(deleteError.message, "error"));
      setIsDeleting(false);
    }
  }

  return (
    <ConfirmDialog
      title="Delete LLM configuration?"
      message={`${configurationName} will be removed and agents using it will stop working until they are assigned another model. This can't be undone.`}
      confirmLabel="Delete"
      cancelLabel="Cancel"
      closeLabel="Close"
      isConfirming={isDeleting}
      onConfirm={() => void handleConfirm()}
      onCancel={onCancel}
    />
  );
}
