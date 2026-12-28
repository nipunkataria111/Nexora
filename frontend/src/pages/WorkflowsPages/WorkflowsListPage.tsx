import { WorkflowsListView } from "../../features/workflows";
import { WORKFLOWS_LIST_TRAIL } from "./workflowsBreadcrumbs";

export default function WorkflowsListPage() {
  return <WorkflowsListView breadcrumbTrail={WORKFLOWS_LIST_TRAIL} />;
}
