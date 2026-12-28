import { Badge } from "../../../components/Badge";
import { DataTable, type DataTableColumn } from "../../../components/DataTable";
import { Panel } from "../../../components/Panel";
import { TextLink } from "../../../components/TextLink";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { describeEffect, describeUnusable } from "../../integrations";
import type { ToolRecord } from "../toolsApi";
import styles from "./IntegrationToolGroups.module.scss";

type IntegrationTool = ToolRecord & { integration: NonNullable<ToolRecord["integration"]> };

function isIntegrationTool(tool: ToolRecord): tool is IntegrationTool {
  return tool.integration !== null;
}

const COLUMNS: DataTableColumn<IntegrationTool>[] = [
  {
    id: "name",
    header: "Tool",
    renderCell: (tool) => (
      <div className={styles.stack}>
        <strong>{tool.name}</strong>
        <span className={styles.detail}>{tool.description}</span>
      </div>
    ),
  },
  {
    id: "policy",
    header: "Policy",
    renderCell: (tool) => (
      <div className={styles.badges}>
        <Badge tone="info">{describeEffect(tool.effect)}</Badge>
        {tool.requiresApproval && <Badge tone="warning">Needs approval</Badge>}
      </div>
    ),
  },
  {
    id: "status",
    header: "Status",
    renderCell: (tool) => (
      <div className={styles.stack}>
        <Badge tone={tool.integration.isAvailable ? "success" : "neutral"}>
          {tool.integration.isAvailable ? "Available" : "Unavailable"}
        </Badge>
        {tool.integration.unavailableReason && (
          <span className={styles.detail}>
            {describeUnusable(tool.integration.unavailableReason)}
          </span>
        )}
      </div>
    ),
  },
];

/** Tools that come from integrations, one section each. They are managed where they come from. */
export function IntegrationToolGroups({ tools }: { tools: readonly ToolRecord[] }) {
  const integrationTools = tools.filter(isIntegrationTool);
  const integrations = new Map(
    integrationTools.map((tool) => [tool.integration.id, tool.integration.name]),
  );
  return (
    <>
      {[...integrations]
        .sort(([, firstName], [, secondName]) => firstName.localeCompare(secondName))
        .map(([integrationId, name]) => (
          <Panel
            key={integrationId}
            title={name}
            subtitle="Integration tools are reviewed and activated on the Integrations screen."
            headerActions={
              <TextLink to={`${ROUTE_PATHS.integrations}?integration=${integrationId}`}>
                Manage {name}
              </TextLink>
            }
            bodySpacing="flush"
            className={styles.group}
          >
            <DataTable
              caption={`Tools of ${name}`}
              columns={COLUMNS}
              rows={integrationTools.filter((tool) => tool.integration.id === integrationId)}
              getRowKey={(tool) => tool.id}
              isLoading={false}
              loadingMessage="Loading tools…"
              emptyMessage="No tools."
              isEmbedded
            />
          </Panel>
        ))}
    </>
  );
}
