import { AddProjectView } from "../../features/projectConfiguration";
import { PROJECT_CONFIGURATION_PARENT_TRAIL } from "./projectBreadcrumbs";

export default function AddProjectPage() {
  return <AddProjectView parentBreadcrumbTrail={PROJECT_CONFIGURATION_PARENT_TRAIL} />;
}
