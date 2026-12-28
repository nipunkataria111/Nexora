/**
 * Some backend resources (projects, agents, skills) expect the client to choose the id.
 * A URL-safe slug of the name plus a short random suffix keeps it readable and avoids collisions.
 */
export function buildSlugId(
  name: string,
  fallbackPrefix: string,
  randomSuffix: string = crypto.randomUUID().slice(0, 6),
): string {
  const slug = name
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
  return `${slug || fallbackPrefix}-${randomSuffix}`;
}
