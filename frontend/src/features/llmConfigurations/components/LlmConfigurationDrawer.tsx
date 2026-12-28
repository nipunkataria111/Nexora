import { useState } from "react";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { Modal } from "../../../components/Modal";
import { StatusMessage } from "../../../components/StatusMessage";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { useLlmConfigurationDetail } from "../hooks/useLlmConfigurationDetail";
import { describeFailedConnectionTest } from "../llmConfigurationLabels";
import { retestLlmConfiguration } from "../store/llmConfigurationsSlice";
import { ConnectionStatusBadge } from "./ConnectionStatusBadge";
import { LlmConfigurationDetails } from "./LlmConfigurationDetails";

interface LlmConfigurationDrawerProps {
  configurationId: string;
  onClose: () => void;
  onEdit: (configurationId: string) => void;
  onDelete: (configurationId: string) => void;
}

export function LlmConfigurationDrawer({
  configurationId,
  onClose,
  onEdit,
  onDelete,
}: LlmConfigurationDrawerProps) {
  const dispatch = useAppDispatch();
  const { detail, isLoading, error, reload } = useLlmConfigurationDetail(configurationId);
  const [isTesting, setIsTesting] = useState(false);

  async function handleTestConnection() {
    setIsTesting(true);
    try {
      const { result } = await dispatch(retestLlmConfiguration(configurationId)).unwrap();
      dispatch(
        result.hasPassed
          ? toastShown("Connection test passed.", "success")
          : toastShown(describeFailedConnectionTest(result), "error"),
      );
    } catch (rejection) {
      const testError = rejection as SerializedAppError;
      if (testError.code !== "UNAUTHORIZED") dispatch(toastShown(testError.message, "error"));
    } finally {
      setIsTesting(false);
    }
  }

  if (!detail) {
    return (
      <Modal
        variant="drawer"
        title="LLM configuration"
        closeLabel="Close details"
        onClose={onClose}
      >
        {isLoading ? (
          <StatusMessage tone="loading" message="Loading configuration…" />
        ) : (
          <StatusMessage
            tone="error"
            message={error?.message ?? "We couldn't load this configuration."}
            retryLabel="Try again"
            onRetry={reload}
          />
        )}
      </Modal>
    );
  }

  return (
    <Modal
      variant="drawer"
      title={detail.provider}
      subtitle={
        <>
          <ConnectionStatusBadge status={detail.status} />
          {detail.isDefault && <Badge tone="info">Default</Badge>}
        </>
      }
      closeLabel="Close details"
      onClose={onClose}
      footerEnd={
        <>
          <Button
            variant="danger"
            leadingIcon="trash-danger"
            onClick={() => onDelete(detail.id)}
            disabled={isTesting}
          >
            Delete
          </Button>
          <Button
            variant="secondary"
            leadingIcon="plug"
            onClick={() => void handleTestConnection()}
            isLoading={isTesting}
          >
            Test connection
          </Button>
          <Button
            variant="primary"
            leadingIcon="pencil-inverse"
            onClick={() => onEdit(detail.id)}
            disabled={isTesting}
          >
            Edit
          </Button>
        </>
      }
    >
      <LlmConfigurationDetails detail={detail} />
    </Modal>
  );
}
