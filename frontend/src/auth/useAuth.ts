import { useAppSelector } from "../store/hooks";

export function useAuth() {
  const status = useAppSelector((state) => state.auth.status);
  const user = useAppSelector((state) => state.auth.user);
  const approvalMessage = useAppSelector((state) => state.auth.approvalMessage);
  const unavailableMessage = useAppSelector((state) => state.auth.unavailableMessage);
  return {
    status,
    user,
    approvalMessage,
    unavailableMessage,
    isAuthenticated: status === "authenticated",
  };
}
