import { KnowledgeView } from "../../features/knowledge";
import { findNavigationItem } from "../../layouts/AppShell/navigation";

const KNOWLEDGE_TRAIL: readonly string[] = findNavigationItem("knowledge").breadcrumbTrail;

export default function KnowledgePage() {
  return <KnowledgeView breadcrumbTrail={KNOWLEDGE_TRAIL} />;
}
