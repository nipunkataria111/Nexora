import { HistoryView } from "../../features/history";
import { findNavigationItem } from "../../layouts/AppShell/navigation";

const HISTORY_TRAIL: readonly string[] = findNavigationItem("history").breadcrumbTrail;

export default function HistoryPage() {
  return <HistoryView breadcrumbTrail={HISTORY_TRAIL} />;
}
