import { IntegrationsView } from "../../features/integrations";
import { findNavigationItem } from "../../layouts/AppShell/navigation";

const { breadcrumbTrail } = findNavigationItem("integrations");

export default function IntegrationsPage() {
  return <IntegrationsView breadcrumbTrail={breadcrumbTrail} />;
}
