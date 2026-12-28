import { useParams } from "react-router";
import { AgentSkillView } from "../../features/agents";
import { AGENTS_PARENT_TRAIL } from "./agentsBreadcrumbs";

export default function AgentSkillViewPage() {
  const { agentId = "", skillId = "" } = useParams();
  return (
    <AgentSkillView
      key={`${agentId}/${skillId}`}
      agentId={agentId}
      skillId={skillId}
      parentBreadcrumbTrail={AGENTS_PARENT_TRAIL}
    />
  );
}
