import { SystemLimitsView } from "../../features/systemLimits";
import { findNavigationItem } from "../../layouts/AppShell/navigation";

const { breadcrumbTrail } = findNavigationItem("run-limits");

export default function SystemLimitsPage() {
  return <SystemLimitsView breadcrumbTrail={breadcrumbTrail} />;
}
