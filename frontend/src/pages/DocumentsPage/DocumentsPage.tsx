import { DocumentsView } from "../../features/documents";
import { findNavigationItem } from "../../layouts/AppShell/navigation";

const DOCUMENTS_TRAIL: readonly string[] = findNavigationItem("documents").breadcrumbTrail;

export default function DocumentsPage() {
  return <DocumentsView breadcrumbTrail={DOCUMENTS_TRAIL} />;
}
