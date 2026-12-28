import { useState } from "react";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { notifyFailure } from "../hooks/notifyFailure";
import { removeRole } from "../store/usersRolesSlice";
import type { Role } from "../types";
import { pluralize } from "../usersRolesLabels";

interface DeleteRoleDialogProps {
  role: Role;
  assignedUserCount: number | null;
  onCancel: () => void;
  onDeleted: (roleId: string) => void;
}

export function DeleteRoleDialog({
  role,
  assignedUserCount,
  onCancel,
  onDeleted,
}: DeleteRoleDialogProps) {
  const dispatch = useAppDispatch();
  const [isDeleting, setIsDeleting] = useState(false);

  async function handleConfirm() {
    setIsDeleting(true);
    try {
      await dispatch(removeRole(role.id)).unwrap();
      dispatch(toastShown(`${role.name} was deleted.`, "success"));
      onDeleted(role.id);
    } catch (rejection) {
      notifyFailure(dispatch, rejection);
      setIsDeleting(false);
    }
  }

  const impact =
    assignedUserCount && assignedUserCount > 0
      ? ` ${pluralize(assignedUserCount, "user")} currently ${assignedUserCount === 1 ? "holds" : "hold"} it and will lose the access it grants.`
      : "";

  return (
    <ConfirmDialog
      title="Delete role?"
      message={`${role.name} will be removed.${impact} This can't be undone.`}
      confirmLabel="Delete"
      cancelLabel="Cancel"
      closeLabel="Close"
      isConfirming={isDeleting}
      onConfirm={() => void handleConfirm()}
      onCancel={onCancel}
    />
  );
}
