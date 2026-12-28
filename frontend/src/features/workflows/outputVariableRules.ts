/**
 * Rules for a step's output variable (the backend's `writes` key). UX only: the backend
 * re-validates. The validation, the input's `maxLength` and the messages in `workflowLabels.ts`
 * all read these, so a rule changes in one place.
 */
export const OUTPUT_VARIABLE_MAX_LENGTH = 64;

/** A letter or underscore first, then letters, digits or underscores. */
export const OUTPUT_VARIABLE_PATTERN = /^[A-Za-z_][A-Za-z0-9_]*$/;
