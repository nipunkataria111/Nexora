import { useState, type FormEvent } from "react";
import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { StatusMessage } from "../../../components/StatusMessage";
import { TextInput } from "../../../components/TextInput";
import { reportError, toAppError } from "../../../errors";
import { PageHeader } from "../../../layouts/AppShell/PageHeader";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { saveSystemLimits } from "../api/systemLimitsApi";
import { useSystemLimits } from "../hooks/useSystemLimits";
import { findLimitField, SYSTEM_LIMIT_FIELDS } from "../systemLimitFields";
import {
  listUnsetLimits,
  readFormValues,
  toFormValues,
  type SystemLimitFormErrors,
  type SystemLimitFormValues,
} from "../systemLimitsForm";
import type { LimitWarning, SystemLimits } from "../types";
import styles from "./SystemLimitsView.module.scss";

const PAGE_TITLE = "Run Limits";
const PAGE_DESCRIPTION =
  "The most any agent or run may use. Every agent's own limits must stay within these, and a new limit applies to the next run. Nothing is preset: runs are refused until each limit is set.";
const SAVED_MESSAGE = "Run limits saved.";
const LOAD_FAILED_MESSAGE = "Couldn't load the run limits.";

function describeWarning(warning: LimitWarning): string {
  const subject =
    warning.kind === "projects"
      ? `${warning.count} ${warning.count === 1 ? "project has" : "projects have"}`
      : `${warning.count} ${warning.count === 1 ? "agent has" : "agents have"}`;
  const label = findLimitField(warning.limit).label.toLowerCase();
  return `${subject} a value above the new ${label}. Their next run is refused until it is lowered or this limit is raised.`;
}

interface SystemLimitsFormProps {
  limits: SystemLimits;
  onSaved: (limits: SystemLimits) => void;
}

function SystemLimitsForm({ limits, onSaved }: SystemLimitsFormProps) {
  const dispatch = useAppDispatch();
  const [formValues, setFormValues] = useState<SystemLimitFormValues>(() => toFormValues(limits));
  const [fieldErrors, setFieldErrors] = useState<SystemLimitFormErrors>({});
  const [warnings, setWarnings] = useState<LimitWarning[]>([]);
  const [isSaving, setIsSaving] = useState(false);
  const savedValues = toFormValues(limits);
  const hasChanges = SYSTEM_LIMIT_FIELDS.some(
    (field) => formValues[field.name].trim() !== savedValues[field.name],
  );
  const unsetFields = listUnsetLimits(limits);
  // Most limits refuse every run while unset; the workflow ceilings only refuse publishing the workflows that use them.
  const workflowBlockers = unsetFields.filter((field) => field.unsetBlocks === "workflows");
  const runBlockers = unsetFields.filter((field) => field.unsetBlocks !== "workflows");

  function changeField(name: keyof SystemLimitFormValues, value: string) {
    setFormValues((previous) => ({ ...previous, [name]: value }));
    setFieldErrors((previous) => ({ ...previous, [name]: undefined }));
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const checked = readFormValues(formValues);
    setFieldErrors(checked.errors);
    if (!checked.limits) return;
    setIsSaving(true);
    try {
      const saved = await saveSystemLimits(checked.limits);
      setFormValues(toFormValues(saved.limits));
      setWarnings(saved.warnings);
      onSaved(saved.limits);
      dispatch(toastShown(SAVED_MESSAGE, "success"));
    } catch (thrownError) {
      const appError = toAppError(thrownError);
      reportError(appError, { action: "systemLimits/save" });
      dispatch(toastShown(appError.message, "error"));
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <form className={styles.form} onSubmit={handleSubmit} noValidate>
      {runBlockers.length > 0 && (
        <p className={styles.notice} role="status">
          Not set yet: {runBlockers.map((field) => field.label.toLowerCase()).join(", ")}. Runs are
          refused until every limit has a value.
        </p>
      )}
      {workflowBlockers.length > 0 && (
        <p className={styles.notice} role="status">
          Not set yet: {workflowBlockers.map((field) => field.label.toLowerCase()).join(", ")}.
          Workflows that use {workflowBlockers.length === 1 ? "it" : "them"} can&apos;t be published
          until {workflowBlockers.length === 1 ? "it has" : "they have"} a value.
        </p>
      )}
      <div className={styles.fields}>
        {SYSTEM_LIMIT_FIELDS.map((field) => (
          <FormField
            key={field.name}
            label={field.label}
            helperText={field.helperText}
            errorMessage={fieldErrors[field.name]}
          >
            {(controlProps) => (
              <TextInput
                {...controlProps}
                type="number"
                min={field.allowsZero ? 0 : field.kind === "integer" ? 1 : undefined}
                step={field.kind === "integer" ? 1 : "any"}
                value={formValues[field.name]}
                disabled={isSaving}
                onChange={(event) => changeField(field.name, event.target.value)}
              />
            )}
          </FormField>
        ))}
      </div>
      {warnings.length > 0 && (
        <ul className={styles.warnings} role="alert">
          {warnings.map((warning) => (
            <li key={warning.limit}>{describeWarning(warning)}</li>
          ))}
        </ul>
      )}
      <div className={styles.actions}>
        <Button type="submit" variant="primary" isLoading={isSaving} disabled={!hasChanges}>
          Save limits
        </Button>
      </div>
    </form>
  );
}

interface SystemLimitsViewProps {
  breadcrumbTrail: readonly string[];
}

/** The administrator's screen for the system run limits. */
export function SystemLimitsView({ breadcrumbTrail }: SystemLimitsViewProps) {
  const { state, reload, replace } = useSystemLimits();
  return (
    <div className={styles.view}>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title={PAGE_TITLE}
        description={PAGE_DESCRIPTION}
      />
      {state.status === "loading" && <StatusMessage tone="loading" message="Loading run limits…" />}
      {state.status === "failed" && (
        <StatusMessage
          tone="error"
          message={`${LOAD_FAILED_MESSAGE} ${state.message}`}
          retryLabel="Try again"
          onRetry={reload}
        />
      )}
      {state.status === "ready" && <SystemLimitsForm limits={state.limits} onSaved={replace} />}
    </div>
  );
}
