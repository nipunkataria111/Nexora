import { useParams } from "react-router";
import { AgentEditorView } from "../../features/agents";
import { AGENTS_PARENT_TRAIL } from "./agentsBreadcrumbs";

/** Create (/agents/new) and edit (/agents/:agentId/edit) share one form. */
export default function AgentEditorPage() {
  const { agentId = null } = useParams();
  return (
    <AgentEditorView
      key={agentId ?? "new"}
      agentId={agentId}
      parentBreadcrumbTrail={AGENTS_PARENT_TRAIL}
    />
  );
}
