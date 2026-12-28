import { AgentsListView } from "../../features/agents";
import { AGENTS_LIST_TRAIL } from "./agentsBreadcrumbs";

export default function AgentsListPage() {
  return <AgentsListView breadcrumbTrail={AGENTS_LIST_TRAIL} />;
}
