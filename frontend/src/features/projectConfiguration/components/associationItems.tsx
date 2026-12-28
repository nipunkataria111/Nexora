import { Badge } from "../../../components/Badge";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { INTEGRATION_STATUS_DISPLAY, KNOWLEDGE_STATUS_DISPLAY } from "../projectLabels";
import type { ProjectIntegration, ProjectKnowledgeItem } from "../types";
import type { AssociationItem } from "./AssociationList";

/** List rows shared by the Configure sections and the project overview tabs. */
export function toKnowledgeItem(knowledgeItem: ProjectKnowledgeItem): AssociationItem {
  const statusDisplay = KNOWLEDGE_STATUS_DISPLAY[knowledgeItem.status];
  return {
    id: knowledgeItem.id,
    title: knowledgeItem.name,
    subtitle: `${knowledgeItem.category} · ${knowledgeItem.source}`,
    openPath: ROUTE_PATHS.knowledge,
    trailing: <Badge tone={statusDisplay.tone}>{statusDisplay.label}</Badge>,
  };
}

export function toIntegrationItem(integration: ProjectIntegration): AssociationItem {
  const statusDisplay = INTEGRATION_STATUS_DISPLAY[integration.status];
  return {
    id: integration.id,
    title: integration.name,
    subtitle: `${integration.category} · ${integration.host}`,
    openPath: ROUTE_PATHS.integrations,
    trailing: <Badge tone={statusDisplay.tone}>{statusDisplay.label}</Badge>,
  };
}
