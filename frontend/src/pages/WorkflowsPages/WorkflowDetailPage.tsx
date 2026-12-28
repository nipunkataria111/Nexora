import { useParams } from "react-router";
import { WorkflowDetailView } from "../../features/workflows";
import { WORKFLOWS_PARENT_TRAIL } from "./workflowsBreadcrumbs";

export default function WorkflowDetailPage() {
  const { workflowId = "" } = useParams();
  // Keyed so switching workflows resets per-workflow UI state (builder draft, edit mode).
  return (
    <WorkflowDetailView
      key={workflowId}
      workflowId={workflowId}
      parentBreadcrumbTrail={WORKFLOWS_PARENT_TRAIL}
    />
  );
}
