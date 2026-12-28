import { useEffect, useId } from "react";
import { OptionSelect } from "../../../components/OptionSelect";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import {
  loadProjects,
  selectActiveProject,
  selectProjectListStatus,
  selectProjects,
  switchActiveProject,
} from "../store/projectsSlice";

/** A page that picks the project itself (e.g. Configure) instead of the active project. */
export interface ProjectSwitcherSelection {
  projectId: string;
  onSelect: (projectId: string) => void;
}

interface ProjectSwitcherProps {
  selection?: ProjectSwitcherSelection;
}

/**
 * Top-bar "Active project" switcher. The choice is remembered across reloads. With `selection`
 * it shows and changes that page's own project and leaves the active project alone.
 */
export function ProjectSwitcher({ selection }: ProjectSwitcherProps) {
  const dispatch = useAppDispatch();
  const switcherId = useId();
  const projects = useAppSelector(selectProjects);
  const activeProject = useAppSelector(selectActiveProject);
  const listStatus = useAppSelector(selectProjectListStatus);
  const accessTestProfile = useAppSelector((state) => state.authorization.accessTestProfile);

  useEffect(() => {
    if (listStatus === "idle") void dispatch(loadProjects());
  }, [dispatch, listStatus]);

  if (selection) {
    const selectedProject = projects.find((project) => project.id === selection.projectId);
    const choices = projects.filter(
      (project) =>
        accessTestProfile?.kind !== "project-role" || project.id === accessTestProfile.projectId,
    );
    return (
      <OptionSelect
        id={switcherId}
        variant="compact"
        caption="Project"
        aria-label={`Project: ${selectedProject?.name ?? "none selected"}`}
        leadingIcon="nav-projects"
        options={choices.map((project) => ({ value: project.id, label: project.name }))}
        value={selection.projectId}
        placeholder="Select a project"
        emptyMessage="No projects available."
        onValueChange={selection.onSelect}
      />
    );
  }

  if (!activeProject) return null;

  return (
    <OptionSelect
      id={switcherId}
      variant="compact"
      caption="Active project"
      aria-label={`Active project: ${activeProject.name}`}
      leadingIcon="nav-projects"
      options={projects.map((project) => ({ value: project.id, label: project.name }))}
      value={activeProject.id}
      placeholder="Select a project"
      emptyMessage="No projects available."
      onValueChange={(projectId) => dispatch(switchActiveProject(projectId))}
    />
  );
}
