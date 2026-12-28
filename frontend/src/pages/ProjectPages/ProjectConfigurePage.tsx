import { useParams } from "react-router";
import { ProjectConfigureView } from "../../features/projectConfiguration";
import { PROJECT_CONFIGURATION_PARENT_TRAIL } from "./projectBreadcrumbs";

export default function ProjectConfigurePage() {
  const { projectId = "" } = useParams();
  // Keyed so switching projects in the picker resets the banner and edit state.
  return (
    <ProjectConfigureView
      key={projectId}
      projectId={projectId}
      parentBreadcrumbTrail={PROJECT_CONFIGURATION_PARENT_TRAIL}
    />
  );
}
