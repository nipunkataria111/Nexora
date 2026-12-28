import {
  useEffect,
  useId,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
  type ReactNode,
} from "react";
import { Button } from "../../../../components/Button";
import { Icon } from "../../../../components/Icon";
import { TextArea } from "../../../../components/TextArea";
import { toAppError } from "../../../../errors";
import {
  ACCEPT_ATTRIBUTE,
  createAttachment,
  getAttachmentFile,
  revokeAttachmentPreviews,
  validateAttachmentFiles,
} from "../../attachmentRules";
import type { DocumentProgress } from "../../documents/documentPipeline";
import type { ChatAttachment } from "../../types";
import { DocumentProgressPanel } from "../DocumentProgressCard/DocumentProgressCard";
import { FileAttachment } from "../FileAttachment/FileAttachment";
import type { AgentCardData, InputFormData } from "../../thread/threadTypes";
import { describeAnswerState, type AnswerState } from "../../humanInput/answerState";
import type { QuestionAnswer } from "../../humanInput/runInputRequests";
import type { AnswerInProgress } from "../../store/aiWorkspaceSlice";
import {
  EMPTY_ANSWER_WITH_DOCUMENTS_MESSAGE,
  EMPTY_CHOICE_ONLY_MESSAGE,
  EMPTY_CHOICE_WITH_DOCUMENTS_MESSAGE,
  INPUT_ATTACH_LABEL,
  INPUT_DETAILS_LABEL,
  INPUT_FORM_HINT,
  INPUT_FORM_LABEL,
  INPUT_FORM_SUBMIT,
  INPUT_NEXT_LABEL,
  INPUT_OPTIONS_LABEL,
  INPUT_PREVIOUS_LABEL,
  INPUT_UPLOADING_HINT,
  describeMultipleChoice,
  describeQuestionPosition,
} from "../../thread/workspaceCopy";
import { AgentCard } from "../AgentCard/AgentCard";
import styles from "./InputRequestCard.module.scss";

/** A question as the form needs it: what it accepts as an answer. */
export interface FormQuestion extends InputFormData {
  /** The question's id; null answers the oldest open one (simulated fixtures). */
  inputId: string | null;
}

/** What the person has filled in for one question, kept while they move between questions. */
interface AnswerDraft {
  selectedOptions: string[];
  text: string;
  attachments: ChatAttachment[];
}

interface InputAnswerFormProps<Question extends FormQuestion> {
  /** The open questions, oldest first; any number of them. */
  questions: readonly Question[];
  /**
   * Delivers the answers, all together. It must reject when the backend did not accept them: the
   * form then shows why, keeps the choices and text of what wasn't sent, and never presents it as
   * sent.
   */
  onSubmitAnswers: (answers: QuestionAnswer[]) => Promise<void>;
  /** An answer (these, or a reply from the message box) is being sent: nothing can change. */
  isLocked?: boolean;
  /** The documents of the answer being prepared, shown instead of the attachments. */
  documentProgress?: readonly DocumentProgress[];
  /** Puts the form of the question on screen where that question is shown. */
  children?: (question: Question, form: ReactNode) => ReactNode;
}

function keyOf(question: FormQuestion): string {
  return question.inputId ?? "";
}

function startDraft(question: FormQuestion): AnswerDraft {
  return { selectedOptions: [], text: question.initialAnswer ?? "", attachments: [] };
}

function isUnanswered({ selectedOptions, text, attachments }: AnswerDraft): boolean {
  return selectedOptions.length === 0 && !text.trim() && attachments.length === 0;
}

function describeEmptyAnswer(hasOptions: boolean, allowsText: boolean): string {
  if (!allowsText) return EMPTY_CHOICE_ONLY_MESSAGE;
  return hasOptions ? EMPTY_CHOICE_WITH_DOCUMENTS_MESSAGE : EMPTY_ANSWER_WITH_DOCUMENTS_MESSAGE;
}

/**
 * The answers to the open questions, one question on screen at a time: Previous and Next move
 * between them without losing anything, and the last one submits them all together. A single
 * question has no steps, only the submit button.
 *
 * Offered options are picked with radio buttons (or checkboxes when several are allowed, up to the
 * limit); the text box takes a custom answer or more context. The picks and the text are sent
 * apart. Documents (PDF, DOCX; several at once) can be attached; they are indexed before the answer
 * is sent, and listed in it. A question that accepts only its options shows just those.
 */
export function InputAnswerForm<Question extends FormQuestion>({
  questions,
  onSubmitAnswers,
  isLocked = false,
  documentProgress = [],
  children,
}: InputAnswerFormProps<Question>) {
  const [drafts, setDrafts] = useState<Record<string, AnswerDraft>>({});
  const [currentKey, setCurrentKey] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  /** The questions being sent: they stay as they are until the backend has replied. */
  const [questionsBeingSent, setQuestionsBeingSent] = useState<readonly Question[] | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const fieldId = useId();
  const errorId = useId();
  const optionsName = useId();

  // Unsent attachments hold their files and preview URLs; release them when the form goes away.
  const draftsRef = useRef(drafts);
  useEffect(() => {
    draftsRef.current = drafts;
  }, [drafts]);
  useEffect(
    () => () =>
      revokeAttachmentPreviews(
        Object.values(draftsRef.current).flatMap((draft) => draft.attachments),
      ),
    [],
  );

  const shown = questionsBeingSent ?? questions;
  // A question that was closed meanwhile is no longer found: the first one is shown then.
  const index = Math.max(
    0,
    shown.findIndex((question) => keyOf(question) === currentKey),
  );
  const current = shown[index];
  if (!current) return null;

  const key = keyOf(current);
  const draftOf = (question: Question) => drafts[keyOf(question)] ?? startDraft(question);
  const { selectedOptions, text, attachments } = draftOf(current);
  const options = current.options ?? [];
  const allowsMultiple = current.allowsMultiple ?? false;
  const maxSelections = current.maxSelections ?? null;
  const allowsText = current.allowsText ?? true;
  const hasOptions = options.length > 0;
  const hasSteps = shown.length > 1;
  const isLast = index === shown.length - 1;
  const isAtLimit = maxSelections !== null && selectedOptions.length >= maxSelections;
  const isSubmitting = questionsBeingSent !== null;
  const isDisabled = isSubmitting || isLocked;
  const isPreparingDocuments = documentProgress.length > 0;

  function changeDraft(change: (draft: AnswerDraft) => Partial<AnswerDraft>) {
    const question = current;
    setDrafts((all) => {
      const draft = all[keyOf(question)] ?? startDraft(question);
      return { ...all, [keyOf(question)]: { ...draft, ...change(draft) } };
    });
  }

  function show(position: number) {
    setCurrentKey(keyOf(shown[position]));
    setErrorMessage(null);
  }

  function handleFilesChosen(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    const { accepted, errors } = validateAttachmentFiles(files, attachments.length);
    if (accepted.length > 0) {
      const added = accepted.map(createAttachment);
      changeDraft((draft) => ({ attachments: [...draft.attachments, ...added] }));
    }
    setErrorMessage(errors.length > 0 ? errors.join(" ") : null);
  }

  function removeAttachment(attachment: ChatAttachment) {
    revokeAttachmentPreviews([attachment]);
    changeDraft((draft) => ({
      attachments: draft.attachments.filter((candidate) => candidate.id !== attachment.id),
    }));
  }

  function handleChange(event: ChangeEvent<HTMLTextAreaElement>) {
    const { value } = event.target;
    changeDraft(() => ({ text: value }));
    setErrorMessage(null);
  }

  function choose(option: string) {
    changeDraft(() => ({ selectedOptions: [option] }));
    setErrorMessage(null);
  }

  function clearChoice() {
    changeDraft(() => ({ selectedOptions: [] }));
    setErrorMessage(null);
  }

  /** Adds or removes an option, in the order they are offered. */
  function toggle(option: string) {
    changeDraft((draft) => ({
      selectedOptions: draft.selectedOptions.includes(option)
        ? draft.selectedOptions.filter((picked) => picked !== option)
        : options.filter(
            (offered) => offered === option || draft.selectedOptions.includes(offered),
          ),
    }));
    setErrorMessage(null);
  }

  async function submitAnswers() {
    // Every question needs an answer: the first one without is shown, saying what it needs.
    const missing = shown.find((question) => isUnanswered(draftOf(question)));
    if (missing) {
      setCurrentKey(keyOf(missing));
      setErrorMessage(
        describeEmptyAnswer((missing.options ?? []).length > 0, missing.allowsText ?? true),
      );
      return;
    }
    const answers = shown.map((question) => {
      const draft = draftOf(question);
      return {
        inputId: question.inputId,
        answer: {
          selectedOptions: draft.selectedOptions,
          response: draft.text.trim(),
          files: draft.attachments.flatMap((attachment) => getAttachmentFile(attachment.id) ?? []),
        },
      };
    });
    setCurrentKey(key);
    setErrorMessage(null);
    setQuestionsBeingSent(shown);
    try {
      await onSubmitAnswers(answers);
      revokeAttachmentPreviews(shown.flatMap((question) => draftOf(question).attachments));
      setDrafts({});
      setCurrentKey(null);
    } catch (thrownError) {
      setErrorMessage(toAppError(thrownError).message);
    } finally {
      setQuestionsBeingSent(null);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isDisabled) return;
    if (isLast) void submitAnswers();
    else show(index + 1);
  }

  const form = (
    <form className={styles.form} onSubmit={handleSubmit} noValidate data-input-request>
      {hasSteps && (
        <p className={styles.position} aria-live="polite">
          {describeQuestionPosition(index + 1, shown.length)}
        </p>
      )}
      {hasOptions && (
        <fieldset key={key} className={styles.options} disabled={isDisabled}>
          <legend className={styles.label}>
            {allowsMultiple ? describeMultipleChoice(maxSelections) : INPUT_OPTIONS_LABEL}
          </legend>
          {options.map((option) => {
            const isPicked = selectedOptions.includes(option);
            return (
              <label key={option} className={styles.option}>
                <input
                  type={allowsMultiple ? "checkbox" : "radio"}
                  name={`${optionsName}-${key}`}
                  value={option}
                  checked={isPicked}
                  disabled={allowsMultiple && isAtLimit && !isPicked}
                  onChange={() => (allowsMultiple ? toggle(option) : choose(option))}
                  // A picked radio doesn't fire onChange; clicking it again (or Space) unpicks it.
                  onClick={() => {
                    if (!allowsMultiple && isPicked) clearChoice();
                  }}
                  aria-description={
                    !allowsMultiple && isPicked ? "Selected. Select again to clear." : undefined
                  }
                />
                <span>{option}</span>
              </label>
            );
          })}
        </fieldset>
      )}
      {allowsText && (
        <>
          <label htmlFor={fieldId} className={styles.label}>
            {hasOptions ? INPUT_DETAILS_LABEL : INPUT_FORM_LABEL}
          </label>
          <TextArea
            key={key}
            id={fieldId}
            className={styles.answer}
            rows={3}
            aria-invalid={errorMessage ? true : undefined}
            aria-describedby={errorMessage ? errorId : undefined}
            value={text}
            disabled={isDisabled}
            onChange={handleChange}
          />
        </>
      )}
      {isPreparingDocuments ? (
        <DocumentProgressPanel documents={documentProgress} waitingAction="Your answer is sent" />
      ) : (
        attachments.length > 0 && (
          <ul className={styles.attachments} aria-label="Attached documents">
            {attachments.map((attachment) => (
              <li key={attachment.id}>
                <FileAttachment
                  attachment={attachment}
                  onRemove={isDisabled ? undefined : () => removeAttachment(attachment)}
                />
              </li>
            ))}
          </ul>
        )
      )}
      {errorMessage && (
        <p id={errorId} className={styles.error} role="alert">
          {errorMessage}
        </p>
      )}
      <div className={styles.actions}>
        {allowsText && (
          <>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept={ACCEPT_ATTRIBUTE}
              className={styles.fileInput}
              tabIndex={-1}
              aria-hidden="true"
              onChange={handleFilesChosen}
            />
            <button
              type="button"
              className={styles.attachButton}
              aria-label={INPUT_ATTACH_LABEL}
              title={INPUT_ATTACH_LABEL}
              disabled={isDisabled}
              onClick={() => fileInputRef.current?.click()}
            >
              <Icon name="attach" size="lg" />
            </button>
          </>
        )}
        {hasSteps && (
          <Button disabled={isDisabled || index === 0} onClick={() => show(index - 1)}>
            {INPUT_PREVIOUS_LABEL}
          </Button>
        )}
        {/* Separate keys: a click on Next must never carry over to the submit button. */}
        {isLast ? (
          <Button
            key="submit"
            type="submit"
            variant="primary"
            isLoading={isSubmitting}
            disabled={isLocked && !isSubmitting}
          >
            {INPUT_FORM_SUBMIT}
          </Button>
        ) : (
          <Button
            key="next"
            variant="primary"
            disabled={isDisabled}
            onClick={() => show(index + 1)}
          >
            {INPUT_NEXT_LABEL}
          </Button>
        )}
        {/* A reply from the message box answers one question, so it is only offered for one. */}
        {allowsText && (
          <span className={styles.hint}>
            {(isSubmitting && attachments.length > 0) || isPreparingDocuments
              ? INPUT_UPLOADING_HINT
              : !hasSteps && INPUT_FORM_HINT}
          </span>
        )}
      </div>
    </form>
  );

  return children ? children(current, form) : form;
}

/** A question shown as a message of the conversation. */
export interface QuestionCard {
  inputId: string | null;
  card: AgentCardData;
  form: InputFormData | null;
}

interface InputRequestCardProps {
  /** The open questions, oldest first. */
  requests: readonly QuestionCard[];
  onSubmitAnswers: (answers: QuestionAnswer[]) => Promise<void>;
  answerInProgress?: AnswerInProgress | null;
}

/**
 * The questions of agents that cannot continue without a person, as a message of the conversation:
 * the question, why, and an answer box, one question at a time. Used when the run's live activity
 * isn't shown; otherwise the questions sit with their agent there.
 */
export function InputRequestCard({
  requests,
  onSubmitAnswers,
  answerInProgress = null,
}: InputRequestCardProps) {
  const questions = requests.flatMap(({ inputId, card, form }) =>
    form ? [{ ...form, inputId, card }] : [],
  );
  const answerState: AnswerState = describeAnswerState(
    answerInProgress,
    questions.map((question) => question.inputId),
  );
  if (questions.length === 0) {
    return requests.map((request) => <AgentCard key={request.inputId} card={request.card} />);
  }
  return (
    <InputAnswerForm questions={questions} onSubmitAnswers={onSubmitAnswers} {...answerState}>
      {(question, form) => <AgentCard card={question.card}>{form}</AgentCard>}
    </InputAnswerForm>
  );
}
