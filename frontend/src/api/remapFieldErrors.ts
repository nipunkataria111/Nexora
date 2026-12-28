import { AppError } from "../errors";

/**
 * Runs a request and renames backend field names in its validation errors to the UI's form
 * field names (e.g. `baseUrl` → `endpoint`), so errors land next to the right input.
 */
export async function withFieldErrorNames<TResult>(
  request: Promise<TResult>,
  fieldNameMap: Readonly<Record<string, string>>,
): Promise<TResult> {
  try {
    return await request;
  } catch (requestError) {
    if (!(requestError instanceof AppError) || !requestError.fieldErrors) throw requestError;
    const renamedFieldErrors: Record<string, string> = {};
    Object.entries(requestError.fieldErrors).forEach(([fieldName, message]) => {
      renamedFieldErrors[fieldNameMap[fieldName] ?? fieldName] = message;
    });
    throw new AppError(
      requestError.code,
      requestError.message,
      requestError.cause,
      renamedFieldErrors,
    );
  }
}
