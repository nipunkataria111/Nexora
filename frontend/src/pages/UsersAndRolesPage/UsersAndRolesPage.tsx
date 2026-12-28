import { UsersRolesView } from "../../features/usersRoles";
import { findNavigationItem } from "../../layouts/AppShell/navigation";

const { breadcrumbTrail } = findNavigationItem("users-and-roles");

export default function UsersAndRolesPage() {
  return <UsersRolesView breadcrumbTrail={breadcrumbTrail} />;
}
