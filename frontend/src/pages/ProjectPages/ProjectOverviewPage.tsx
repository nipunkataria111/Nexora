import { useParams } from "react-router";
import { ProjectOverviewView } from "../../features/projectConfiguration";
import { PROJECT_CONFIGURATION_PARENT_TRAIL } from "./projectBreadcrumbs";

export default function ProjectOverviewPage() {
  const { projectId = "" } = useParams();
  return (
    <ProjectOverviewView
      key={projectId}
      projectId={projectId}
      parentBreadcrumbTrail={PROJECT_CONFIGURATION_PARENT_TRAIL}
    />
  );
}
