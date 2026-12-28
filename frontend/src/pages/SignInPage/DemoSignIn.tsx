import { useDemoSignIn } from "../../auth/useDemoSignIn";
import { Button } from "../../components/Button";
import styles from "./SignInPage.module.scss";

/** Local development only: signs in as the backend's demo user. */
export function DemoSignIn() {
  const { signIn, isSigningIn, errorMessage } = useDemoSignIn();
  return (
    <div className={styles.actions}>
      <p className={styles.hint}>Continue as the demo administrator of this machine.</p>
      <Button variant="primary" isLoading={isSigningIn} onClick={signIn}>
        Sign in as demo user
      </Button>
      {errorMessage && (
        <p className={styles.error} role="alert">
          {errorMessage}
        </p>
      )}
    </div>
  );
}
