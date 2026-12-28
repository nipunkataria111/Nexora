import { ProjectListView } from "../../features/projectConfiguration";
import { PROJECT_CONFIGURATION_LIST_TRAIL } from "./projectBreadcrumbs";

export default function ProjectConfigurationListPage() {
  return <ProjectListView breadcrumbTrail={PROJECT_CONFIGURATION_LIST_TRAIL} />;
}
