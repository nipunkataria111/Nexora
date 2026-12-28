import { useState } from "react";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { saveIntegration } from "../store/integrationsSlice";
import type { Integration, IntegrationDescriptor, IntegrationFormValues } from "../types";
import { validateIntegrationForm, type FieldErrors } from "./integrationValidation";

function initialValues(
  existing: Integration | null,
  descriptor: IntegrationDescriptor,
): IntegrationFormValues {
  return {
    name: existing?.name ?? "",
    url: existing?.url ?? "",
    alias: existing?.alias ?? "",
    authType: existing?.authType ?? descriptor.authTypes[0].type,
    oauthScopes: existing?.oauthScopes.join(" ") ?? "",
    timeoutSeconds: existing?.timeoutSeconds?.toString() ?? "",
    enabled: existing?.enabled ?? true,
  };
}

export function useIntegrationForm(
  existing: Integration | null,
  descriptor: IntegrationDescriptor,
  onSaved: (saved: Integration) => void,
) {
  const dispatch = useAppDispatch();
  const [values, setValues] = useState(() => initialValues(existing, descriptor));
  const [fieldErrors, setFieldErrors] = useState<FieldErrors<IntegrationFormValues>>({});
  const [formError, setFormError] = useState("");
  const [isSaving, setIsSaving] = useState(false);

  function updateField<TField extends keyof IntegrationFormValues>(
    field: TField,
    value: IntegrationFormValues[TField],
  ) {
    setValues((current) => ({ ...current, [field]: value }));
    setFieldErrors((current) => ({ ...current, [field]: undefined }));
  }

  async function submit() {
    const errors = validateIntegrationForm(values, descriptor);
    setFieldErrors(errors);
    setFormError("");
    if (Object.keys(errors).length > 0) return;
    setIsSaving(true);
    try {
      const saved = await dispatch(saveIntegration({ existing, values })).unwrap();
      dispatch(toastShown(`${saved.name} saved.`, "success"));
      onSaved(saved);
    } catch (rejection) {
      const failure = rejection as SerializedAppError;
      if (failure.code === "VALIDATION_ERROR") {
        setFieldErrors(failure.fieldErrors ?? {});
        setFormError(failure.message);
      } else if (failure.code !== "UNAUTHORIZED") {
        setFormError(failure.message);
      }
      setIsSaving(false);
    }
  }

  return { values, fieldErrors, formError, isSaving, updateField, submit: () => void submit() };
}
