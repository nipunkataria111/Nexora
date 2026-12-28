const UUID_HEX = /^[0-9a-f]{32}$/i;

/**
 * The library lists a skill as `skill-<32 hex>`, while some endpoints return the same id as a
 * UUID. The library's form is used everywhere; the backend accepts both.
 */
export function toLibrarySkillId(skillId: string): string {
  const hex = skillId.replace(/^skill-/i, "").replace(/-/g, "");
  return UUID_HEX.test(hex) ? `skill-${hex.toLowerCase()}` : skillId;
}
