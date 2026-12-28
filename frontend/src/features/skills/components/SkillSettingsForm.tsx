import { FormField } from "../../../components/FormField";
import { SelectInput, type SelectOption } from "../../../components/SelectInput";
import { TextArea } from "../../../components/TextArea";
import { TextInput } from "../../../components/TextInput";
import {
  SKILL_DESCRIPTION_MAX_LENGTH,
  SKILL_NAME_MAX_LENGTH,
  type SkillSettingsErrors,
} from "../hooks/skillValidation";
import { CATEGORY_OPTIONS, SKILL_STATUS_DISPLAY } from "../skillLabels";
import { SKILL_CATEGORIES, type SkillSettingsValues, type SkillStatus } from "../types";
import styles from "./SkillSettingsForm.module.scss";
import { EMPTY_VALUE } from "../../../utils/formatters";

const NO_CATEGORY_VALUE = "";
const CATEGORY_SELECT_OPTIONS: readonly SelectOption<string>[] = [
  { value: NO_CATEGORY_VALUE, label: "Not set" },
  ...CATEGORY_OPTIONS,
];

interface SkillSettingsFormProps {
  settings: SkillSettingsValues;
  status: SkillStatus | null;
  errors: SkillSettingsErrors;
  onFieldChange: <TField extends keyof SkillSettingsValues>(
    fieldName: TField,
    fieldValue: SkillSettingsValues[TField],
  ) => void;
}

/** "Skill settings" card on the Skill Editor (Figma 40:12973, without Instructions to Outputs). */
export function SkillSettingsForm({
  settings,
  status,
  errors,
  onFieldChange,
}: SkillSettingsFormProps) {
  return (
    <div className={styles.form}>
      <div className={styles.topRow}>
        <FormField label="Name" isRequired errorMessage={errors.name}>
          {(controlProps) => (
            <TextInput
              {...controlProps}
              maxLength={SKILL_NAME_MAX_LENGTH}
              value={settings.name}
              onChange={(event) => onFieldChange("name", event.target.value)}
            />
          )}
        </FormField>
        <FormField label="Category">
          {(controlProps) => (
            <SelectInput
              {...controlProps}
              options={CATEGORY_SELECT_OPTIONS}
              value={settings.category ?? NO_CATEGORY_VALUE}
              onValueChange={(category) =>
                onFieldChange(
                  "category",
                  SKILL_CATEGORIES.find((candidate) => candidate === category) ?? null,
                )
              }
            />
          )}
        </FormField>
        {/* Status changes with Publish (Active) or Activate/Deactivate on the skill's page. */}
        <FormField label="Status" helperText="Publishing activates the skill.">
          {(controlProps) => (
            <TextInput
              {...controlProps}
              disabled
              value={status ? SKILL_STATUS_DISPLAY[status].label : EMPTY_VALUE}
            />
          )}
        </FormField>
      </div>

      <FormField
        label="Description"
        isRequired
        helperText="Mirrored into the SKILL.md front matter on save."
        errorMessage={errors.description}
      >
        {(controlProps) => (
          <TextArea
            {...controlProps}
            rows={3}
            maxLength={SKILL_DESCRIPTION_MAX_LENGTH}
            value={settings.description}
            onChange={(event) => onFieldChange("description", event.target.value)}
          />
        )}
      </FormField>
    </div>
  );
}
