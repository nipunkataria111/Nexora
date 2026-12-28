import { useParams } from "react-router";
import { AgentDetailView } from "../../features/agents";
import { AGENTS_PARENT_TRAIL } from "./agentsBreadcrumbs";

export default function AgentDetailPage() {
  const { agentId = "" } = useParams();
  // Keyed so switching agents resets per-agent UI state.
  return (
    <AgentDetailView key={agentId} agentId={agentId} parentBreadcrumbTrail={AGENTS_PARENT_TRAIL} />
  );
}
