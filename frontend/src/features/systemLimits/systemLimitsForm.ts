import { SYSTEM_LIMIT_FIELDS, type SystemLimitField } from "./systemLimitFields";
import type { SystemLimitName, SystemLimits } from "./types";

export type SystemLimitFormValues = Record<SystemLimitName, string>;
export type SystemLimitFormErrors = Partial<Record<SystemLimitName, string>>;

export function toFormValues(limits: SystemLimits): SystemLimitFormValues {
  const formValues = {} as SystemLimitFormValues;
  SYSTEM_LIMIT_FIELDS.forEach((field) => {
    const limit = limits[field.name];
    formValues[field.name] = limit === null ? "" : String(limit);
  });
  return formValues;
}

function describeProblem(field: SystemLimitField): string {
  if (field.kind === "integer") return "Enter a positive whole number, or leave it blank.";
  return field.allowsZero
    ? "Enter a number of 0 or more, or leave it blank."
    : "Enter a number above 0, or leave it blank.";
}

function readLimit(field: SystemLimitField, text: string): number | "invalid" | null {
  const trimmed = text.trim();
  if (trimmed === "") return null;
  const value = Number(trimmed);
  if (!Number.isFinite(value) || value < 0 || (value === 0 && !field.allowsZero)) return "invalid";
  if (field.kind === "integer" && !Number.isSafeInteger(value)) return "invalid";
  return value;
}

/**
 * The form's text as limits (a blank field leaves its limit unset), or the problem with each field.
 * UX only: the backend checks the same rules, plus the ones about number formats.
 */
export function readFormValues(formValues: SystemLimitFormValues): {
  limits: SystemLimits | null;
  errors: SystemLimitFormErrors;
} {
  const limits = {} as SystemLimits;
  const errors: SystemLimitFormErrors = {};
  SYSTEM_LIMIT_FIELDS.forEach((field) => {
    const limit = readLimit(field, formValues[field.name]);
    if (limit === "invalid") errors[field.name] = describeProblem(field);
    else limits[field.name] = limit;
  });
  const { maxOutputTokens, maxRunTokens } = limits;
  if (
    !errors.maxRunTokens &&
    maxOutputTokens != null &&
    maxRunTokens != null &&
    maxRunTokens < maxOutputTokens
  ) {
    errors.maxRunTokens =
      "A run must hold at least one full response: enter at least the output limit.";
  }
  return { limits: Object.keys(errors).length > 0 ? null : limits, errors };
}

/** The limits no one has set yet: runs are refused until each has a value. */
export function listUnsetLimits(limits: SystemLimits): SystemLimitField[] {
  return SYSTEM_LIMIT_FIELDS.filter((field) => limits[field.name] === null);
}
