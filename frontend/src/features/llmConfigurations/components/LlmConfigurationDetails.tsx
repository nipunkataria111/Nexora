import { Badge } from "../../../components/Badge";
import { DefinitionList } from "../../../components/DefinitionList";
import { SummaryCard } from "../../../components/SummaryCard";
import { ConnectionStatusBadge } from "./ConnectionStatusBadge";
import type { LlmConfigurationDetail } from "../types";
import styles from "./LlmConfigurationDetails.module.scss";
import { EMPTY_VALUE } from "../../../utils/formatters";

interface LlmConfigurationDetailsProps {
  detail: LlmConfigurationDetail;
}

export function LlmConfigurationDetails({ detail }: LlmConfigurationDetailsProps) {
  return (
    <div className={styles.details}>
      <SummaryCard
        icon="chip"
        title={detail.provider}
        trailing={detail.isDefault ? <Badge tone="info">Default</Badge> : undefined}
      />
      <DefinitionList
        label="Connection details"
        items={[
          {
            term: "Status",
            description: <ConnectionStatusBadge status={detail.status} />,
          },
          { term: "Endpoint", description: detail.endpoint },
          { term: "Name", description: detail.name || EMPTY_VALUE },
          { term: "API key header", description: detail.apiKeyHeader || "Default" },
          { term: "API key prefix", description: detail.apiKeyPrefix || "None" },
          {
            term: "API key",
            description:
              detail.maskedApiKey ||
              (detail.authMode === "optional" ? "None (not required)" : "Not set"),
          },
          {
            term: "Request timeout",
            description: detail.requestTimeoutSeconds
              ? `${detail.requestTimeoutSeconds} s`
              : "Server default",
          },
        ]}
      />
    </div>
  );
}
