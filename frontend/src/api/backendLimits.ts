import { AppError } from "../errors";

/** For a screen action the backend has no endpoint for: said plainly instead of pretending it worked. */
export function notSupported(what: string): AppError {
  return new AppError(
    "VALIDATION_ERROR",
    `${what} isn't available yet: the backend doesn't support it.`,
  );
}

/**
 * The backend stores no e-mail address for users (it doesn't trust that claim). Screens that name
 * people by address show the user id in address form instead.
 */
const USER_ID_DOMAIN = "@user.id";
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function toUserAddress(email: unknown, userId: string): string {
  return typeof email === "string" && email ? email : `${userId}${USER_ID_DOMAIN}`;
}

/** The user id in a `toUserAddress` value (or a bare id); "" for any other text. */
export function readUserIdFromAddress(address: string): string {
  const text = address.trim().toLowerCase();
  const candidate = text.endsWith(USER_ID_DOMAIN) ? text.slice(0, -USER_ID_DOMAIN.length) : text;
  return UUID_PATTERN.test(candidate) ? candidate : "";
}
