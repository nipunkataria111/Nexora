import { useState } from "react";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { connectAccount } from "../store/integrationsSlice";
import type { AuthTypeDescriptor, HeaderEntry, Integration } from "../types";
import { readCredential } from "./integrationValidation";
import { describeTest } from "./useIntegrationOperations";

function emptyRow(): HeaderEntry {
  return { rowId: crypto.randomUUID(), name: "", value: "" };
}

/** What is typed here is sent once and dropped: it is never kept in the store. */
export function useCredentialForm(
  integration: Integration,
  authType: AuthTypeDescriptor,
  shouldTest: boolean,
  onSaved: () => void,
) {
  const dispatch = useAppDispatch();
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [headerRows, setHeaderRows] = useState<HeaderEntry[]>(() => [emptyRow()]);
  const [formError, setFormError] = useState("");
  const [isSaving, setIsSaving] = useState(false);

  async function submit() {
    const read = readCredential(authType, secrets, headerRows);
    if ("error" in read) {
      setFormError(read.error);
      return;
    }
    setFormError("");
    setIsSaving(true);
    try {
      const { result } = await dispatch(
        connectAccount({ integrationId: integration.id, credential: read.credential, shouldTest }),
      ).unwrap();
      dispatch(
        result
          ? toastShown(describeTest(result), result.ok ? "success" : "error")
          : toastShown(`Your account is connected to ${integration.name}.`, "success"),
      );
      onSaved();
    } catch (rejection) {
      const failure = rejection as SerializedAppError;
      if (failure.code !== "UNAUTHORIZED") setFormError(failure.message);
      setIsSaving(false);
    }
  }

  return {
    secrets,
    headerRows,
    formError,
    isSaving,
    setSecret: (field: string, value: string) =>
      setSecrets((current) => ({ ...current, [field]: value })),
    addHeader: () => setHeaderRows((rows) => [...rows, emptyRow()]),
    removeHeader: (rowId: string) =>
      setHeaderRows((rows) => rows.filter((row) => row.rowId !== rowId)),
    updateHeader: (rowId: string, change: Partial<Pick<HeaderEntry, "name" | "value">>) =>
      setHeaderRows((rows) =>
        rows.map((row) => (row.rowId === rowId ? { ...row, ...change } : row)),
      ),
    submit: () => void submit(),
  };
}
