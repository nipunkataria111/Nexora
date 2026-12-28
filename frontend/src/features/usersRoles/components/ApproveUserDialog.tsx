import { useEffect, useState } from "react";
import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { Modal } from "../../../components/Modal";
import { SelectInput, type SelectOption } from "../../../components/SelectInput";
import { StatusMessage } from "../../../components/StatusMessage";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { fetchProjects } from "../../projects/api/projectsApi";
import type { ProjectSummary } from "../../projects/types";
import { loadRoles, selectRoles } from "../store/usersRolesSlice";
import type { ApplicationUserRecord } from "../types";
import { describeUser } from "../usersRolesLabels";
import { RoleChecklist } from "./RoleChecklist";
import styles from "./UserStatusDialog.module.scss";

const NO_PROJECT_SELECTED = "";

type ProjectsState =
  { status: "loading" } | { status: "ready"; projects: ProjectSummary[] } | { status: "failed" };

interface ApproveUserDialogProps {
  user: ApplicationUserRecord;
  isConfirming: boolean;
  onConfirm: (projectId: string, roleIds: string[]) => void;
  onCancel: () => void;
}

/**
 * Approving puts the user in a project first: an approved account that belongs to no project
 * lands on an empty app. The administrator picks the project and (optionally) its initial roles,
 * and confirming adds the user to it and then approves the account.
 */
export function ApproveUserDialog({
  user,
  isConfirming,
  onConfirm,
  onCancel,
}: ApproveUserDialogProps) {
  const dispatch = useAppDispatch();
  const roles = useAppSelector(selectRoles);
  const [projectsState, setProjectsState] = useState<ProjectsState>({ status: "loading" });
  const [projectId, setProjectId] = useState(NO_PROJECT_SELECTED);
  const [roleIds, setRoleIds] = useState<string[]>([]);
  const [loadCount, setLoadCount] = useState(0);

  useEffect(() => {
    void dispatch(loadRoles());
  }, [dispatch]);

  useEffect(() => {
    let isCurrent = true;
    fetchProjects()
      .then((projects) => isCurrent && setProjectsState({ status: "ready", projects }))
      .catch(() => isCurrent && setProjectsState({ status: "failed" }));
    return () => {
      isCurrent = false;
    };
  }, [loadCount]);

  function retryProjects() {
    setProjectsState({ status: "loading" });
    setLoadCount((count) => count + 1);
  }

  const projects = projectsState.status === "ready" ? projectsState.projects : [];
  const options: SelectOption<string>[] = [
    { value: NO_PROJECT_SELECTED, label: "Select a project" },
    ...projects.map((project) => ({ value: project.id, label: project.name || project.id })),
  ];

  function renderForm() {
    if (projectsState.status === "loading") {
      return <StatusMessage tone="loading" message="Loading projects…" />;
    }
    if (projectsState.status === "failed") {
      return (
        <StatusMessage
          tone="error"
          message="Couldn't load projects."
          retryLabel="Try again"
          onRetry={retryProjects}
        />
      );
    }
    if (projects.length === 0) {
      return <p className={styles.message}>There are no projects to add the user to yet.</p>;
    }
    return (
      <>
        <FormField label="Project">
          {(controlProps) => (
            <SelectInput
              {...controlProps}
              options={options}
              value={projectId}
              disabled={isConfirming}
              onValueChange={setProjectId}
            />
          )}
        </FormField>
        <RoleChecklist
          legend="Roles (select at least one)"
          roles={roles.items}
          selectedRoleIds={roleIds}
          disabled={isConfirming}
          emptyMessage="No roles exist yet. Create one on the Roles tab."
          onChange={setRoleIds}
        />
      </>
    );
  }

  return (
    <Modal
      title="Approve user"
      closeLabel="Close"
      onClose={onCancel}
      footerStart={
        <Button variant="secondary" onClick={onCancel} disabled={isConfirming}>
          Cancel
        </Button>
      }
      footerEnd={
        <Button
          variant="primary"
          isLoading={isConfirming}
          disabled={projectId === NO_PROJECT_SELECTED || roleIds.length === 0}
          onClick={() => onConfirm(projectId, roleIds)}
        >
          Add to project and approve
        </Button>
      }
    >
      <div className={styles.body}>
        <p className={styles.message}>
          Choose the project and the roles {describeUser(user)} will have in it. They are added to
          the project with those roles first and then approved, so they don't land on an empty app.
        </p>
        {renderForm()}
      </div>
    </Modal>
  );
}
