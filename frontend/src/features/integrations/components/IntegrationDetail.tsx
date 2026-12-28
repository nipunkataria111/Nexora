import { useCallback, useEffect, useState } from "react";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { DefinitionList } from "../../../components/DefinitionList";
import { Panel } from "../../../components/Panel";
import { SegmentedControl } from "../../../components/SegmentedControl";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { formatDateTime } from "../../../utils/formatters";
import { useIntegrationOperations } from "../hooks/useIntegrationOperations";
import {
  describeCredential,
  describeFailure,
  describeUnusable,
  hasStoredCredential,
  STATE_BADGES,
  STATUSES_TO_REVIEW,
} from "../integrationLabels";
import {
  loadCatalogTools,
  selectCatalogTools,
  selectCatalogToolsError,
  selectCatalogToolsStatus,
} from "../store/integrationsSlice";
import type { Integration, IntegrationDescriptor } from "../types";
import { CatalogToolTable } from "./CatalogToolTable";
import { ToolReviewModal } from "./ToolReviewModal";
import styles from "./IntegrationDetail.module.scss";

interface IntegrationDetailProps {
  integration: Integration;
  descriptor: IntegrationDescriptor;
  canManage: boolean;
  canManageSecrets: boolean;
  /** The viewer may use tools, so they may connect their own account. */
  canConnectAccount: boolean;
  onConnectAccount: () => void;
  onDisconnectAccount: () => void;
  onDisconnect: () => void;
  onClose: () => void;
}

type ToolFilter = "all" | "review";

function describeMoment(timestamp: string): string {
  return timestamp ? formatDateTime(timestamp) : "Never";
}

export function IntegrationDetail({
  integration,
  descriptor,
  canManage,
  canManageSecrets,
  canConnectAccount,
  onConnectAccount,
  onDisconnectAccount,
  onDisconnect,
  onClose,
}: IntegrationDetailProps) {
  const dispatch = useAppDispatch();
  const tools = useAppSelector((state) => selectCatalogTools(state, integration.id));
  const toolsStatus = useAppSelector((state) => selectCatalogToolsStatus(state, integration.id));
  const toolsError = useAppSelector((state) => selectCatalogToolsError(state, integration.id));
  const [filter, setFilter] = useState<ToolFilter>("all");
  const [reviewedToolId, setReviewedToolId] = useState("");
  const operations = useIntegrationOperations(integration);

  const loadTools = useCallback(() => {
    void dispatch(loadCatalogTools(integration.id));
  }, [dispatch, integration.id]);
  useEffect(() => {
    if (toolsStatus === "idle") loadTools();
  }, [loadTools, toolsStatus]);

  const allTools = tools ?? [];
  const toReview = allTools.filter((tool) => STATUSES_TO_REVIEW.includes(tool.status));
  const reviewedTool = allTools.find((tool) => tool.id === reviewedToolId) ?? null;
  const authType = descriptor.authTypes.find((option) => option.type === integration.authType);
  const takesCredential = (authType?.fields.length ?? 0) > 0;
  const isConnected = hasStoredCredential(integration.credentialState);
  const isBusy = operations.runningOperation !== "";
  const badge = STATE_BADGES[integration.state];

  return (
    <Panel
      title={integration.name}
      subtitle={integration.url}
      headerActions={
        <div className={styles.actions}>
          <Button
            size="sm"
            disabled={!canManage || isBusy}
            isLoading={operations.runningOperation === "test"}
            onClick={operations.test}
          >
            Test connection
          </Button>
          <Button
            size="sm"
            variant="primary"
            disabled={!canManage || isBusy}
            isLoading={operations.runningOperation === "sync"}
            onClick={operations.synchronise}
          >
            Synchronise tools
          </Button>
          {takesCredential && (
            <Button size="sm" disabled={!canConnectAccount || isBusy} onClick={onConnectAccount}>
              {isConnected ? "Replace my credential" : "Connect my account"}
            </Button>
          )}
          {takesCredential && isConnected && (
            <Button size="sm" disabled={isBusy} onClick={onDisconnectAccount}>
              Disconnect my account
            </Button>
          )}
          <Button
            size="sm"
            variant="danger"
            disabled={!canManageSecrets || isBusy || integration.state === "disconnected"}
            onClick={onDisconnect}
          >
            Disconnect integration
          </Button>
          <Button size="sm" variant="ghost" onClick={onClose}>
            Close
          </Button>
        </div>
      }
    >
      <div className={styles.body}>
        {integration.lastError && (
          <p className={styles.failure} role="alert">
            {describeFailure(integration.lastError)} ({describeMoment(integration.lastErrorAt)})
          </p>
        )}
        {integration.problem && (
          <p className={styles.notice}>{describeUnusable(integration.problem)}</p>
        )}
        {takesCredential && (
          <p className={styles.explanation}>
            Everyone connects their own account. A run uses the account of the person who started
            it, and testing or synchronising uses yours.
          </p>
        )}
        <DefinitionList
          columns={3}
          label="Connection"
          items={[
            { term: "Status", description: <Badge tone={badge.tone}>{badge.label}</Badge> },
            { term: "Enabled", description: integration.enabled ? "Yes" : "No" },
            { term: "Tool name prefix", description: integration.alias },
            { term: "Authentication", description: authType?.label ?? integration.authType },
            {
              term: "Your account",
              description: takesCredential
                ? describeCredential(integration.credentialState)
                : "Not needed",
            },
            { term: "Protocol", description: integration.protocolVersion || "Unknown" },
            { term: "Last tested", description: describeMoment(integration.lastTestedAt) },
            { term: "Last synchronised", description: describeMoment(integration.lastSyncedAt) },
          ]}
        />
        <div className={styles.toolbar}>
          <h3 className={styles.heading}>Tools</h3>
          <SegmentedControl
            label="Show tools"
            value={filter}
            onValueChange={setFilter}
            options={[
              { value: "all", label: `All (${allTools.length})` },
              { value: "review", label: `Needs review (${toReview.length})` },
            ]}
          />
        </div>
        <CatalogToolTable
          tools={filter === "review" ? toReview : allTools}
          isLoading={toolsStatus === "idle" || toolsStatus === "loading"}
          errorMessage={toolsError?.message ?? null}
          emptyMessage={
            filter === "review"
              ? "Nothing needs a review."
              : "No tools yet. Synchronise to read what the server offers."
          }
          canManage={canManage}
          busyToolId={operations.runningOperation}
          onRetry={loadTools}
          onReview={setReviewedToolId}
          onSetActive={operations.setActive}
        />
      </div>
      {reviewedTool?.current && (
        <ToolReviewModal
          // A definition that changes while the dialog is open starts a new review.
          key={reviewedTool.current.id}
          integrationId={integration.id}
          tool={reviewedTool}
          descriptor={descriptor}
          onClose={() => setReviewedToolId("")}
        />
      )}
    </Panel>
  );
}
