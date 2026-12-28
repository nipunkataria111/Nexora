import type { FormEvent, ReactNode } from "react";
import { Button } from "../../../components/Button";
import { Panel } from "../../../components/Panel";
import { NOT_AVAILABLE_YET } from "../projectLabels";
import styles from "./ConfigureSectionPanel.module.scss";
import type { ProjectDetail, ProjectUpdate } from "../types";

/** Props every Configure section receives from the page. */
export interface ConfigureSectionProps {
  project: ProjectDetail;
  isEditing: boolean;
  isSaving: boolean;
  canEdit: boolean;
  onStartEditing: () => void;
  onCancel: () => void;
  onSave: (update: ProjectUpdate) => Promise<boolean>;
}

interface ConfigureSectionPanelProps {
  title: string;
  description: string;
  isEditing: boolean;
  isSaving: boolean;
  onStartEditing: () => void;
  onCancel: () => void;
  /** Called on Save; the section builds and validates its own update. */
  onSubmit: () => void;
  /** False when the backend can't save this section yet: Edit is disabled. */
  isEditable?: boolean;
  /** False when the current user's assigned permissions don't allow this edit. */
  canEdit?: boolean;
  children: ReactNode;
}

const SECTION_FORM_ID = "configure-section-form";

/** Section card with Edit, or Cancel / Save while editing (Figma 170:5933 / 170:9307). */
export function ConfigureSectionPanel({
  title,
  description,
  isEditing,
  isSaving,
  onStartEditing,
  onCancel,
  onSubmit,
  isEditable = true,
  canEdit = true,
  children,
}: ConfigureSectionPanelProps) {
  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onSubmit();
  }

  return (
    <Panel
      title={title}
      subtitle={description}
      headerActions={
        isEditing ? (
          <>
            <Button size="sm" onClick={onCancel} disabled={isSaving}>
              Cancel
            </Button>
            <Button
              size="sm"
              variant="primary"
              type="submit"
              form={SECTION_FORM_ID}
              isLoading={isSaving}
            >
              Save
            </Button>
          </>
        ) : isEditable && canEdit ? (
          <Button size="sm" leadingIcon="pencil" onClick={onStartEditing}>
            Edit
          </Button>
        ) : !isEditable ? (
          <>
            <span className={styles.unavailableNote}>{NOT_AVAILABLE_YET}</span>
            <Button size="sm" leadingIcon="pencil" disabled>
              Edit
            </Button>
          </>
        ) : null
      }
    >
      {isEditing ? (
        <form id={SECTION_FORM_ID} onSubmit={handleSubmit} noValidate>
          {children}
        </form>
      ) : (
        children
      )}
    </Panel>
  );
}
