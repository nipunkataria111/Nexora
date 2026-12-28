import { useParams } from "react-router";
import { AgentSkillEditorView } from "../../features/agents";
import { AGENTS_PARENT_TRAIL } from "./agentsBreadcrumbs";

export default function AgentSkillEditorPage() {
  const { agentId = null } = useParams();
  return (
    <AgentSkillEditorView
      key={agentId ?? "new"}
      agentId={agentId}
      parentBreadcrumbTrail={AGENTS_PARENT_TRAIL}
      editorBreadcrumbLabel={agentId ? "Edit agent" : "Create agent"}
    />
  );
}
