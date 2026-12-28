import { Navigate, useLocation } from "react-router";
import { authConfig } from "../../auth/authConfig";
import { useAuth } from "../../auth/useAuth";
import { useSignIn } from "../../auth/useSignIn";
import { Button } from "../../components/Button";
import { StatusMessage } from "../../components/StatusMessage";
import { ROUTE_PATHS } from "../../router/routePaths";
import { isObject } from "../../utils/guards";
import logoMark from "../../assets/icons/logo-mark.svg";
import styles from "./SignInPage.module.scss";
import { DemoSignIn } from "./DemoSignIn";
import { TokenSignInForm } from "./TokenSignInForm";

function readReturnPath(locationState: unknown): string {
  const returnPath = isObject(locationState) ? locationState.from : undefined;
  const isSafeReturnPath =
    typeof returnPath === "string" && returnPath.startsWith("/") && !returnPath.startsWith("//");
  return isSafeReturnPath ? returnPath : ROUTE_PATHS.root;
}

function MicrosoftSignIn() {
  const { signIn, isSigningIn, errorMessage } = useSignIn();
  return (
    <div className={styles.actions}>
      <p className={styles.hint}>Continue with your Microsoft work account.</p>
      <Button variant="primary" isLoading={isSigningIn} onClick={signIn}>
        <svg className={styles.microsoftMark} aria-hidden="true" viewBox="0 0 18 18">
          <path fill="#f25022" d="M1 1h7.5v7.5H1z" />
          <path fill="#7fba00" d="M9.5 1H17v7.5H9.5z" />
          <path fill="#00a4ef" d="M1 9.5h7.5V17H1z" />
          <path fill="#ffb900" d="M9.5 9.5H17V17H9.5z" />
        </svg>
        Sign in with Microsoft
      </Button>
      {errorMessage && (
        <p className={styles.error} role="alert">
          {errorMessage}
        </p>
      )}
    </div>
  );
}

/** Entra sign-in, or (local development only) the demo user or a pasted access token when the dev-only token mode is enabled. */
export default function SignInPage() {
  const location = useLocation();
  const { status, approvalMessage } = useAuth();

  if (status === "authenticated") return <Navigate to={readReturnPath(location.state)} replace />;

  const isTokenMode = authConfig.mode === "token";
  const isDemoMode = authConfig.mode === "demo";
  return (
    <main className={styles.page}>
      <div className={styles.card}>
        <div className={styles.brand} aria-label="NEXORA">
          <span className={styles.brandMark} aria-hidden="true">
            <img src={logoMark} alt="" />
          </span>
          <span className={styles.brandName}>NEXORA</span>
        </div>
        <div className={styles.intro}>
          <p className={styles.eyebrow}>NEXORA WORKSPACE</p>
          <h1 className={styles.title}>Sign in to NEXORA</h1>
          <p className={styles.subtitle}>Sign in to continue to your NEXORA workspace.</p>
        </div>
        {status === "not_approved" && (
          <p className={styles.notice} role="status">
            {approvalMessage}
          </p>
        )}
        {/* Keep the token form mounted while it signs in so its input and errors survive. */}
        {isTokenMode ? (
          <TokenSignInForm />
        ) : isDemoMode ? (
          <DemoSignIn />
        ) : status === "idle" || status === "loading" ? (
          <StatusMessage tone="loading" message="Checking your sign-in…" />
        ) : (
          status !== "not_approved" && <MicrosoftSignIn />
        )}
        <p className={styles.footer}>
          {isDemoMode
            ? "Local demo: no Microsoft account needed"
            : "Secure access with your organization account"}
        </p>
      </div>
    </main>
  );
}
