import type { ActionId } from "../../authorization";
import type { Role } from "./types";

const MANAGE_ROLE: ActionId = "role.manage";

/**
 * May the signed-in user change THIS role? The backend decides per role (subsystem-owned roles never; a role carrying
 * authority the user lacks neither; built-in roles are changeable like any other) and reports it with the list. Absent means it wasn't reported, and the general action gate applies.
 */
export function isRoleChangeable(role: Role): boolean {
  return role.allowedActions === undefined || role.allowedActions.includes(MANAGE_ROLE);
}
