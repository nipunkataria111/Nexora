import { useCallback } from "react";
import { Toast } from "../../../components/Toast";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastDismissed, type ToastNotification } from "../store/notificationsSlice";
import styles from "./ToastViewport.module.scss";

function ToastItem({ toast }: { toast: ToastNotification }) {
  const dispatch = useAppDispatch();
  const handleDismiss = useCallback(() => dispatch(toastDismissed(toast.id)), [dispatch, toast.id]);

  return (
    <Toast
      message={toast.message}
      tone={toast.tone}
      dismissLabel="Dismiss notification"
      onDismiss={handleDismiss}
    />
  );
}

export function ToastViewport() {
  const toasts = useAppSelector((state) => state.notifications.toasts);

  return (
    <div className={styles.viewport}>
      {toasts.map((toast) => (
        <ToastItem key={toast.id} toast={toast} />
      ))}
    </div>
  );
}
