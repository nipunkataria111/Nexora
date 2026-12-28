import type { FormEvent } from "react";
import { authConfig } from "../../auth/authConfig";
import { useTokenSignIn } from "../../auth/useTokenSignIn";
import { Button } from "../../components/Button";
import { FormField } from "../../components/FormField";
import { TextArea } from "../../components/TextArea";
import styles from "./SignInPage.module.scss";

/** Dev-only sign-in: paste an access token issued by the backend's `/auth/login`. */
export function TokenSignInForm() {
  const tokenSignIn = useTokenSignIn();

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    tokenSignIn.signIn();
  }

  return (
    <form className={styles.tokenForm} onSubmit={handleSubmit} noValidate>
      <p className={styles.hint}>
        {authConfig.tokenLoginUrl ? (
          <>
            <a
              className={styles.link}
              href={authConfig.tokenLoginUrl}
              target="_blank"
              rel="noopener noreferrer"
            >
              Get a token from the backend
            </a>{" "}
            (opens in a new tab), then paste it below.
          </>
        ) : (
          "Paste an access token from the backend's /api/v1/auth/login."
        )}
      </p>
      <FormField
        label="Access token"
        isRequired
        helperText="Kept in this tab's memory only. Paste a new one after a reload or when it expires."
        errorMessage={tokenSignIn.errorMessage ?? undefined}
      >
        {(controlProps) => (
          <TextArea
            {...controlProps}
            rows={5}
            spellCheck={false}
            autoComplete="off"
            placeholder="eyJ0eXAiOiJKV1Qi…"
            value={tokenSignIn.tokenInput}
            onChange={(event) => tokenSignIn.setTokenInput(event.target.value)}
          />
        )}
      </FormField>
      <Button
        type="submit"
        variant="primary"
        isLoading={tokenSignIn.isSigningIn}
        disabled={!tokenSignIn.tokenInput.trim()}
      >
        Sign in
      </Button>
    </form>
  );
}
