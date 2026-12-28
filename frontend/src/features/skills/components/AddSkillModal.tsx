import { useRef, useState, type ChangeEvent, type DragEvent, type FormEvent } from "react";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { Icon, type IconName } from "../../../components/Icon";
import { Modal } from "../../../components/Modal";
import { TextArea } from "../../../components/TextArea";
import { TextInput } from "../../../components/TextInput";
import { joinClassNames } from "../../../utils/joinClassNames";
import { SKILL_DESCRIPTION_MAX_LENGTH, SKILL_NAME_MAX_LENGTH } from "../hooks/skillValidation";
import { useAddSkillForm } from "../hooks/useAddSkillForm";
import { UPLOADABLE_SKILL_EXTENSIONS } from "../skillLabels";
import type { SkillCreationMethod } from "../types";
import styles from "./AddSkillModal.module.scss";

const FORM_ID = "add-skill-form";

const CREATION_METHODS: ReadonlyArray<{
  value: SkillCreationMethod;
  label: string;
  description: string;
  icon: IconName;
}> = [
  {
    value: "upload",
    label: "Upload existing skill",
    description: "Use a SKILL.md, script or .zip package",
    icon: "upload",
  },
  {
    value: "manual",
    label: "Create manually",
    description: "Start from a blank SKILL.md template",
    icon: "pencil",
  },
];

function formatFileSize(sizeInBytes: number): string {
  if (sizeInBytes < 1024) return `${sizeInBytes} B`;
  if (sizeInBytes < 1024 * 1024) return `${(sizeInBytes / 1024).toFixed(1)} KB`;
  return `${(sizeInBytes / (1024 * 1024)).toFixed(1)} MB`;
}

interface AddSkillModalProps {
  existingNames: readonly string[];
  onClose: () => void;
}

/** Add Skill (Figma 40:12886): name, description, then upload a file or start blank. */
export function AddSkillModal({ existingNames, onClose }: AddSkillModalProps) {
  const form = useAddSkillForm(existingNames);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [isDraggingOver, setIsDraggingOver] = useState(false);
  const { formValues, fieldErrors, selectedUpload } = form;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    form.submit();
  }

  function handleFileInput(event: ChangeEvent<HTMLInputElement>) {
    const [chosenFile] = Array.from(event.target.files ?? []);
    if (chosenFile) form.selectFile(chosenFile);
    event.target.value = "";
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setIsDraggingOver(false);
    const [droppedFile] = Array.from(event.dataTransfer.files);
    if (droppedFile) form.selectFile(droppedFile);
  }

  return (
    <Modal
      size="sm"
      title="Add Skill"
      subtitle="Name the skill, then upload an existing one or start from a template."
      closeLabel="Close"
      onClose={onClose}
      footerEnd={
        <>
          <Button onClick={onClose} disabled={form.isSaving}>
            Cancel
          </Button>
          <Button
            type="submit"
            form={FORM_ID}
            variant="primary"
            isLoading={form.isSaving}
            disabled={!form.canContinue}
          >
            Continue
            <Icon name="chevron-right" size="lg" />
          </Button>
        </>
      }
    >
      <form id={FORM_ID} className={styles.form} onSubmit={handleSubmit} noValidate>
        <FormField label="Skill Name" isRequired errorMessage={fieldErrors.name}>
          {(controlProps) => (
            <TextInput
              {...controlProps}
              placeholder="e.g. Risk Assessment"
              maxLength={SKILL_NAME_MAX_LENGTH}
              autoComplete="off"
              value={formValues.name}
              onChange={(event) => form.updateText("name", event.target.value)}
            />
          )}
        </FormField>

        <FormField label="Description" isRequired errorMessage={fieldErrors.description}>
          {(controlProps) => (
            <TextArea
              {...controlProps}
              rows={3}
              placeholder="What this skill does, in one or two sentences"
              maxLength={SKILL_DESCRIPTION_MAX_LENGTH}
              value={formValues.description}
              onChange={(event) => form.updateText("description", event.target.value)}
            />
          )}
        </FormField>

        <fieldset className={styles.methods}>
          <legend className={styles.legend}>Creation method</legend>
          <div className={styles.methodGrid}>
            {CREATION_METHODS.map((method) => {
              const isSelected = formValues.creationMethod === method.value;
              return (
                <label
                  key={method.value}
                  className={joinClassNames(styles.methodCard, isSelected && styles.methodSelected)}
                >
                  <input
                    type="radio"
                    name="creation-method"
                    value={method.value}
                    checked={isSelected}
                    className={styles.methodRadio}
                    onChange={() => form.chooseMethod(method.value)}
                  />
                  <Icon name={method.icon} size="2xl" className={styles.methodIcon} />
                  <span>
                    <span className={styles.methodLabel}>{method.label}</span>
                    <span className={styles.methodDescription}>{method.description}</span>
                  </span>
                </label>
              );
            })}
          </div>
        </fieldset>

        {formValues.creationMethod === "upload" && (
          <div className={styles.upload}>
            <div
              className={joinClassNames(styles.dropzone, isDraggingOver && styles.dropzoneActive)}
              onDragOver={(event) => {
                event.preventDefault();
                setIsDraggingOver(true);
              }}
              onDragLeave={() => setIsDraggingOver(false)}
              onDrop={handleDrop}
            >
              <Icon name="upload" size="2xl" className={styles.dropzoneIcon} />
              <p className={styles.dropzoneText}>
                Drag a file here or{" "}
                <button
                  type="button"
                  className={styles.browseButton}
                  onClick={() => fileInputRef.current?.click()}
                >
                  browse
                </button>
              </p>
              <p className={styles.dropzoneHint}>
                Supported: SKILL.md, .py, .json, .txt, and .zip skill packages
              </p>
              <input
                ref={fileInputRef}
                type="file"
                accept={UPLOADABLE_SKILL_EXTENSIONS.join(",")}
                className={styles.hiddenInput}
                tabIndex={-1}
                aria-label="Skill file"
                onChange={handleFileInput}
              />
            </div>
            {selectedUpload && (
              <div className={styles.selectedFile}>
                <Icon name="file" size="lg" className={styles.fileIcon} />
                <span className={styles.fileName}>{selectedUpload.file.name}</span>
                <span className={styles.fileSize}>{formatFileSize(selectedUpload.file.size)}</span>
                <span className={styles.fileStatus}>
                  {selectedUpload.isSupported ? (
                    <Badge tone="success">Supported</Badge>
                  ) : (
                    <Badge tone="danger">Not supported</Badge>
                  )}
                </span>
              </div>
            )}
            {fieldErrors.file && (
              <p className={styles.fileError} role="alert">
                {fieldErrors.file}
              </p>
            )}
          </div>
        )}
      </form>
    </Modal>
  );
}
