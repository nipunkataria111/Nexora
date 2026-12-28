import { useState } from "react";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { reviewTool, type ReviewDecision } from "../store/integrationsSlice";
import type { CatalogTool, IntegrationDescriptor, ReviewFormValues } from "../types";
import {
  claimsDestructive,
  initialReviewValues,
  isApprovalForced,
  offeredEffects,
  validateReview,
  type FieldErrors,
} from "./integrationValidation";

export function useToolReview(
  integrationId: string,
  tool: CatalogTool,
  descriptor: IntegrationDescriptor,
  onDone: () => void,
) {
  const dispatch = useAppDispatch();
  const [values, setValues] = useState(() => initialReviewValues(tool));
  const [fieldErrors, setFieldErrors] = useState<FieldErrors<ReviewFormValues>>({});
  const [formError, setFormError] = useState("");
  const [pendingDecision, setPendingDecision] = useState<ReviewDecision["kind"] | "">("");
  const isDestructive = claimsDestructive(tool.current);
  const isApprovalLocked = isApprovalForced(descriptor.review, values.effect, isDestructive);

  function updateField<TField extends keyof ReviewFormValues>(
    field: TField,
    value: ReviewFormValues[TField],
  ) {
    setValues((current) => ({ ...current, [field]: value }));
    setFieldErrors((current) => ({ ...current, [field]: undefined }));
  }

  async function decide(decision: ReviewDecision, doneMessage: string) {
    setPendingDecision(decision.kind);
    setFormError("");
    try {
      await dispatch(reviewTool({ integrationId, catalogToolId: tool.id, decision })).unwrap();
      dispatch(toastShown(doneMessage, "success"));
      onDone();
    } catch (rejection) {
      const failure = rejection as SerializedAppError;
      if (failure.code !== "UNAUTHORIZED") setFormError(failure.message);
      setPendingDecision("");
    }
  }

  function approve() {
    const errors = validateReview(
      values,
      descriptor.review,
      descriptor.maxTimeoutSeconds,
      isDestructive,
    );
    setFieldErrors(errors);
    if (Object.keys(errors).length > 0 || !tool.current) return;
    const reviewed = { ...values, requiresApproval: values.requiresApproval || isApprovalLocked };
    void decide(
      { kind: "approve", definitionId: tool.current.id, values: reviewed },
      reviewed.activate
        ? `${tool.remoteName} approved and activated.`
        : `${tool.remoteName} approved.`,
    );
  }

  function reject() {
    if (!tool.current) return;
    void decide({ kind: "reject", definitionId: tool.current.id }, `${tool.remoteName} rejected.`);
  }

  return {
    values,
    fieldErrors,
    formError,
    pendingDecision,
    effects: offeredEffects(descriptor.review, isDestructive),
    isApprovalLocked,
    updateField,
    approve,
    reject,
  };
}
