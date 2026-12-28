import { requireAction, requireAnyOf } from "../../authorization";

/** The backend decides who holds each; platform administrators keep what they had. */
export const CAN_VIEW_DOCUMENTS = requireAnyOf(
  requireAction("platform.administer"),
  requireAction("document.read"),
);
export const CAN_DELETE_DOCUMENTS = requireAnyOf(
  requireAction("platform.administer"),
  requireAction("document.delete"),
);
