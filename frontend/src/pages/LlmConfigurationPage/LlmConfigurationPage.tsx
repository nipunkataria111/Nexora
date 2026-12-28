import { LlmConfigurationsView } from "../../features/llmConfigurations";
import { findNavigationItem } from "../../layouts/AppShell/navigation";

const { breadcrumbTrail } = findNavigationItem("llm-configuration");

export default function LlmConfigurationPage() {
  return <LlmConfigurationsView breadcrumbTrail={breadcrumbTrail} />;
}
