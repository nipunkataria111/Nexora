import { useEffect, useState } from "react";
import { reportError, toAppError, type SerializedAppError } from "../../../errors";
import { toastShown } from "../../notifications";
import { useAppDispatch } from "../../../store/hooks";
import {
  fetchLlmProviders,
  testLlmConnectionDraft,
  toBackendProvider,
} from "../api/llmConfigurationsApi";
import { describeFailedConnectionTest } from "../llmConfigurationLabels";
import { saveLlmConfiguration } from "../store/llmConfigurationsSlice";
import type {
  LlmConfigurationDetail,
  LlmConfigurationFormField,
  LlmConfigurationFormValues,
  LlmProviderDescriptor,
} from "../types";
import {
  validateLlmConfigurationForm,
  type LlmConfigurationFieldErrors,
} from "./llmConfigurationValidation";

function buildInitialValues(
  existingDetail: LlmConfigurationDetail | null,
): LlmConfigurationFormValues {
  if (existingDetail) {
    return {
      name: existingDetail.name,
      // A legacy free-text provider is read as its registry key.
      provider: existingDetail.providerKey || toBackendProvider(existingDetail.provider),
      endpoint: existingDetail.endpoint,
      apiKeyHeader: existingDetail.apiKeyHeader,
      apiKeyPrefix: existingDetail.apiKeyPrefix,
      apiKey: "",
      requiresAuth: existingDetail.authMode === "required" || existingDetail.maskedApiKey !== "",
      requestTimeoutSeconds: existingDetail.requestTimeoutSeconds?.toString() ?? "",
    };
  }
  return {
    name: "",
    provider: "",
    endpoint: "",
    apiKeyHeader: "",
    apiKeyPrefix: "",
    apiKey: "",
    requiresAuth: true,
    requestTimeoutSeconds: "",
  };
}

const FORM_FIELDS: readonly LlmConfigurationFormField[] = [
  "name",
  "provider",
  "endpoint",
  "apiKeyHeader",
  "apiKeyPrefix",
  "apiKey",
  "requestTimeoutSeconds",
];

function pickFormFieldErrors(fieldErrors: Record<string, string> | undefined) {
  const formFieldErrors: LlmConfigurationFieldErrors = {};
  Object.entries(fieldErrors ?? {}).forEach(([fieldName, fieldMessage]) => {
    const field = FORM_FIELDS.find((candidate) => candidate === fieldName);
    if (field) formFieldErrors[field] = fieldMessage;
  });
  return formFieldErrors;
}

interface UseLlmConfigurationFormOptions {
  existingDetail: LlmConfigurationDetail | null;
  onSaved: (savedDetail: LlmConfigurationDetail) => void;
}

export function useLlmConfigurationForm({
  existingDetail,
  onSaved,
}: UseLlmConfigurationFormOptions) {
  const dispatch = useAppDispatch();
  const isEditing = existingDetail !== null;
  const [formValues, setFormValues] = useState(() => buildInitialValues(existingDetail));
  const [fieldErrors, setFieldErrors] = useState<LlmConfigurationFieldErrors>({});
  const [isSaving, setIsSaving] = useState(false);
  const [isTesting, setIsTesting] = useState(false);
  const [providers, setProviders] = useState<LlmProviderDescriptor[]>([]);
  const [providersFailed, setProvidersFailed] = useState(false);

  useEffect(() => {
    let isCurrent = true;
    fetchLlmProviders().then(
      (loaded) => isCurrent && setProviders(loaded),
      () => isCurrent && setProvidersFailed(true),
    );
    return () => {
      isCurrent = false;
    };
  }, []);

  const selectedProvider =
    providers.find((provider) => provider.key === formValues.provider) ?? null;

  function updateField<TField extends keyof LlmConfigurationFormValues>(
    fieldName: TField,
    fieldValue: LlmConfigurationFormValues[TField],
  ) {
    setFormValues((previousValues) => ({ ...previousValues, [fieldName]: fieldValue }));
    setFieldErrors((previousErrors) => ({ ...previousErrors, [fieldName]: undefined }));
  }

  /** Choosing a provider applies its rules: its usual endpoint (never overwriting one typed in) and auth. */
  function chooseProvider(providerKey: string) {
    const provider = providers.find((candidate) => candidate.key === providerKey);
    setFormValues((previousValues) => {
      const previousDefault = providers.find(
        (candidate) => candidate.key === previousValues.provider,
      )?.defaultBaseUrl;
      const keepsEndpoint =
        previousValues.endpoint.trim() !== "" && previousValues.endpoint !== previousDefault;
      return {
        ...previousValues,
        provider: providerKey,
        endpoint: keepsEndpoint ? previousValues.endpoint : (provider?.defaultBaseUrl ?? ""),
        requiresAuth: provider?.auth !== "optional",
        apiKey: provider?.auth === "optional" ? "" : previousValues.apiKey,
      };
    });
    setFieldErrors((previousErrors) => ({
      ...previousErrors,
      provider: undefined,
      endpoint: undefined,
      apiKey: undefined,
    }));
  }

  function runValidation(): boolean {
    const validationErrors = validateLlmConfigurationForm(formValues, {
      // Editing keeps a stored key; an optional key newly turned on must be entered.
      isApiKeyRequired: !isEditing || (formValues.requiresAuth && !existingDetail?.maskedApiKey),
      provider: selectedProvider,
    });
    setFieldErrors(validationErrors);
    return Object.keys(validationErrors).length === 0;
  }

  async function submitForm() {
    if (!runValidation()) return;
    setIsSaving(true);
    try {
      const savedDetail = await dispatch(
        saveLlmConfiguration({ configurationId: existingDetail?.id ?? null, formValues }),
      ).unwrap();
      dispatch(
        toastShown(
          isEditing ? "LLM configuration updated." : "LLM configuration added.",
          "success",
        ),
      );
      onSaved(savedDetail);
    } catch (rejection) {
      const saveError = rejection as SerializedAppError;
      if (saveError.code === "VALIDATION_ERROR") {
        setFieldErrors(pickFormFieldErrors(saveError.fieldErrors));
      }
      if (saveError.code !== "UNAUTHORIZED") dispatch(toastShown(saveError.message, "error"));
    } finally {
      setIsSaving(false);
    }
  }

  async function testConnection() {
    if (!runValidation()) return;
    setIsTesting(true);
    try {
      const testResult = await testLlmConnectionDraft(formValues, existingDetail?.id ?? null);
      dispatch(
        testResult.hasPassed
          ? toastShown("Connection test passed.", "success")
          : toastShown(describeFailedConnectionTest(testResult), "error"),
      );
    } catch (thrownError) {
      const appError = toAppError(thrownError);
      if (appError.code === "VALIDATION_ERROR") {
        setFieldErrors(pickFormFieldErrors(appError.fieldErrors));
      } else if (appError.code !== "UNAUTHORIZED") {
        reportError(appError, { action: "llmConfigurations/testDraft" });
      }
      if (appError.code !== "UNAUTHORIZED") dispatch(toastShown(appError.message, "error"));
    } finally {
      setIsTesting(false);
    }
  }

  return {
    formValues,
    fieldErrors,
    isEditing,
    isSaving,
    isTesting,
    providers,
    providersFailed,
    selectedProvider,
    updateField,
    chooseProvider,
    submitForm,
    testConnection,
  };
}
