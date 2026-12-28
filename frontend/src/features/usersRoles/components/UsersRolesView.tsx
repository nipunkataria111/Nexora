import { useSearchParams } from "react-router";
import {
  AccessDenied,
  useAuthorization,
  type AccessRequirement,
  requireAction,
} from "../../../authorization";
import { Tabs, type TabDefinition } from "../../../components/Tabs";
import { PageHeader } from "../../../layouts/AppShell/PageHeader";
import { USERS_ROLES_TAB_IDS, type UsersRolesTabId } from "../usersRolesLabels";
import { PermissionsTab } from "./PermissionsTab";
import { RolesTab } from "./RolesTab";
import { UsersTab } from "./UsersTab";

const TAB_SEARCH_PARAM = "tab";

/** Each tab reads from endpoints guarded by its own permission, so a tab appears only with it. */
const TABS: readonly (TabDefinition<UsersRolesTabId> & { access: AccessRequirement })[] = [
  { id: "users", label: "Users", access: requireAction("user.read") },
  { id: "roles", label: "Roles", access: requireAction("role.read") },
  { id: "permissions", label: "Permissions", access: requireAction("permission.read") },
];

interface UsersRolesViewProps {
  breadcrumbTrail: readonly string[];
}

export function UsersRolesView({ breadcrumbTrail }: UsersRolesViewProps) {
  const [searchParams, setSearchParams] = useSearchParams();
  const { can } = useAuthorization();
  const visibleTabs = TABS.filter((tab) => can(tab.access));

  if (visibleTabs.length === 0) return <AccessDenied />;

  // The tab lives in the URL, so a refresh or a shared link lands on the same one. A tab the
  // person can't use falls back to the first one they can.
  const requestedTabId = USERS_ROLES_TAB_IDS.find(
    (tabId) => tabId === searchParams.get(TAB_SEARCH_PARAM),
  );
  const activeTabId = visibleTabs.some((tab) => tab.id === requestedTabId)
    ? (requestedTabId ?? visibleTabs[0].id)
    : visibleTabs[0].id;

  return (
    <>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title="Users & Roles"
        description="Approve users, assign roles per project, and manage the permissions each role grants. The permission catalogue is defined by the backend and is read-only here."
      />
      <Tabs
        label="Users and roles sections"
        idPrefix="users-roles"
        tabs={visibleTabs}
        activeTabId={activeTabId}
        onTabChange={(tabId) => setSearchParams({ [TAB_SEARCH_PARAM]: tabId }, { replace: true })}
      >
        {activeTabId === "users" && <UsersTab />}
        {activeTabId === "roles" && <RolesTab />}
        {activeTabId === "permissions" && <PermissionsTab />}
      </Tabs>
    </>
  );
}
