import type { ReactNode } from "react";
import { useActionAccess } from "./useAuthorization";
import type { AccessRequirement } from "./types";

interface AuthorizedActionProps {
  requirement: AccessRequirement;
  /** Receives props for the action's button: disabled (with a reason) unless access is granted. */
  children: (buttonProps: ReturnType<typeof useActionAccess>["buttonProps"]) => ReactNode;
}

/** Action-level authorization for one control, in JSX: `<AuthorizedAction …>{(p) => <Button {...p} />}</…>`. */
export function AuthorizedAction({ requirement, children }: AuthorizedActionProps) {
  const { buttonProps } = useActionAccess(requirement);
  return children(buttonProps);
}
