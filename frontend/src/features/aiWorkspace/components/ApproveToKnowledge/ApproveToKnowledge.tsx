import { useEffect, useRef, useState } from "react";
import { Button } from "../../../../components/Button";
import { reportError, toAppError } from "../../../../errors";
import { useAppDispatch } from "../../../../store/hooks";
import {
  approveKnowledgeDocument,
  fetchRunKnowledgeDocument,
  isDuplicateTitleError,
} from "../../../knowledge";
import { toastShown } from "../../../notifications";
import type { RunReference } from "../../types";
import styles from "./ApproveToKnowledge.module.scss";
import { SaveToKnowledgeDialog } from "./SaveToKnowledgeDialog";

export const SAVE_FAILED_MESSAGE = "The document couldn't be saved to Knowledge.";

type SaveState = { phase: "idle" | "saving" | "saved" } | { phase: "failed"; message: string };

interface ApproveToKnowledgeProps {
  run: RunReference;
  /** "header" sits the button in a row of actions; "below" (the default) sits it under the document. */
  placement?: "below" | "header";
  /** A name the person already chose for the document (e.g. on its card); offered in the dialog. */
  suggestedName?: string;
  /** Called with the saved document's name once it is saved to Knowledge. */
  onSaved?: (name: string) => void;
}

/**
 * "Approve & Save to Knowledge" for a run's generated document. The click opens a dialog that
 * names the document, and saving there is the approval; the backend then saves the run's own final
 * output (only the name is sent from the screen), once per run. On opening, it asks the backend whether this run was already saved, so the state
 * survives a refresh or a new sign-in.
 */
export function ApproveToKnowledge({
  run,
  placement = "below",
  suggestedName = "",
  onSaved,
}: ApproveToKnowledgeProps) {
  const dispatch = useAppDispatch();
  const [state, setState] = useState<SaveState>({ phase: "idle" });
  const inFlight = useRef(false);
  const [isNaming, setIsNaming] = useState(false);
  // Kept so that a retry offers the name the person chose.
  const [chosenName, setChosenName] = useState("");
  const [refusedName, setRefusedName] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    fetchRunKnowledgeDocument(run.runId, controller.signal)
      .then((saved) => {
        if (saved && !controller.signal.aborted) setState({ phase: "saved" });
      })
      // Not knowing is not an error: the button stays, and the backend refuses a second save anyway.
      .catch(() => undefined);
    return () => controller.abort();
  }, [run.runId]);

  async function approve(name: string) {
    if (inFlight.current) return; // a double click is one request
    inFlight.current = true;
    setState({ phase: "saving" });
    setChosenName(name);
    try {
      const saved = await approveKnowledgeDocument(run.projectId, run.runId, name);
      setState({ phase: "saved" });
      onSaved?.(saved.title || name);
      setIsNaming(false);
      dispatch(toastShown("The document was saved to Knowledge.", "success"));
    } catch (thrownError) {
      // A taken name is for the dialog to say: the person picks another one there.
      if (isDuplicateTitleError(thrownError)) {
        setRefusedName(name);
        setState({ phase: "idle" });
        return;
      }
      setIsNaming(false);
      const appError = toAppError(thrownError);
      reportError(appError, { action: "approveKnowledgeDocument" });
      setState({ phase: "failed", message: appError.message || SAVE_FAILED_MESSAGE });
    } finally {
      inFlight.current = false;
    }
  }

  const isSaved = state.phase === "saved";
  return (
    <div className={placement === "header" ? styles.inHeader : styles.approve}>
      <Button
        size="sm"
        variant={isSaved ? "secondary" : "primary"}
        leadingIcon={isSaved ? "check-circle" : "file"}
        isLoading={state.phase === "saving"}
        disabled={isSaved || state.phase === "saving"}
        onClick={() => setIsNaming(true)}
      >
        {isSaved
          ? "Saved to Knowledge"
          : state.phase === "saving"
            ? "Saving…"
            : state.phase === "failed"
              ? "Retry saving to Knowledge"
              : "Approve & Save to Knowledge"}
      </Button>
      {isNaming && (
        <SaveToKnowledgeDialog
          projectId={run.projectId}
          initialName={chosenName || suggestedName}
          refusedName={refusedName}
          isSaving={state.phase === "saving"}
          onCancel={() => setIsNaming(false)}
          onSave={(name) => void approve(name)}
        />
      )}
      {isSaved && (
        // In a header the button's own label says it is saved; the sentence is for screen readers.
        <p className={placement === "header" ? styles.srOnly : styles.note} role="status">
          Saved. You can find it under Knowledge.
        </p>
      )}
      {state.phase === "failed" && (
        <p className={styles.error} role="alert">
          {state.message}
        </p>
      )}
    </div>
  );
}
