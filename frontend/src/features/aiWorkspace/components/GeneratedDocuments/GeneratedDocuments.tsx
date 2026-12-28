import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Badge } from "../../../../components/Badge";
import { Icon } from "../../../../components/Icon";
import { Modal } from "../../../../components/Modal";
import { fetchRunKnowledgeDocument } from "../../../knowledge";
import { prepareOutput, type OutputFormat } from "../../outputFormat";
import { getArtifactFileName } from "../../services/artifactDownload";
import type { ArtifactSummary, RunFiles, RunReference } from "../../types";
import { ApproveToKnowledge } from "../ApproveToKnowledge/ApproveToKnowledge";
import { WorkflowOutput } from "../WorkflowOutput/WorkflowOutput";
import styles from "./GeneratedDocuments.module.scss";

const FORMAT_LABELS: Readonly<Record<OutputFormat, string>> = {
  markdown: "Markdown",
  json: "JSON",
  plain: "Text",
};

const FALLBACK_TITLE = "Workflow output";

interface GeneratedDocumentsProps {
  /** The run's final output, when it produced one. */
  output: { text: string; run: RunReference | null; defaultTitle: string } | null;
  /** The files the run generated, if the backend kept any. */
  files: RunFiles | null;
  onDownloadArtifact: (run: RunReference, artifact: ArtifactSummary) => void;
}

/** "DOCX", "PDF", "MD": the file's extension, or its media type when the name has none. */
function describeFileFormat(artifact: ArtifactSummary): string {
  const name = getArtifactFileName(artifact);
  const extension = name.includes(".") ? name.slice(name.lastIndexOf(".") + 1) : "";
  const fromType = artifact.contentType.split("/").at(-1)?.split(";")[0] ?? "";
  return (extension || fromType || "File").toUpperCase();
}

interface DocumentCardProps {
  title: string;
  isTitleEditable?: boolean;
  onTitleChange?: (title: string) => void;
  details: string[];
  status: { label: string; tone: "success" | "neutral" | "warning" } | null;
  onOpen: () => void;
}

/** One generated document: icon, editable title, format · version, status and an Open action. */
function DocumentCard({
  title,
  isTitleEditable = false,
  onTitleChange,
  details,
  status,
  onOpen,
}: DocumentCardProps) {
  const [isEditing, setIsEditing] = useState(false);
  const [draft, setDraft] = useState(title);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (isEditing) inputRef.current?.select();
  }, [isEditing]);

  function commit() {
    const next = draft.trim();
    setIsEditing(false);
    if (next && next !== title) onTitleChange?.(next);
    else setDraft(title);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") commit();
    if (event.key === "Escape") {
      setDraft(title);
      setIsEditing(false);
    }
  }

  return (
    <li className={styles.card}>
      <span className={styles.icon} aria-hidden="true">
        <Icon name="file" size="lg" />
      </span>
      <div className={styles.text}>
        {isEditing ? (
          <input
            ref={inputRef}
            className={styles.titleInput}
            value={draft}
            maxLength={300}
            aria-label="Document title"
            onChange={(event) => setDraft(event.target.value)}
            onBlur={commit}
            onKeyDown={handleKeyDown}
          />
        ) : (
          <p className={styles.title}>
            <span className={styles.titleText} title={title}>
              {title}
            </span>
            {isTitleEditable && (
              <button
                type="button"
                className={styles.rename}
                aria-label={`Rename ${title}`}
                onClick={() => {
                  setDraft(title);
                  setIsEditing(true);
                }}
              >
                <Icon name="pencil" size="xs" />
              </button>
            )}
          </p>
        )}
        <p className={styles.details}>
          {details.join(" · ")}
          {status && (
            <>
              {details.length > 0 && " · "}
              <Badge tone={status.tone}>{status.label}</Badge>
            </>
          )}
        </p>
      </div>
      <button type="button" className={styles.open} aria-label={`Open ${title}`} onClick={onOpen}>
        Open
      </button>
    </li>
  );
}

/** The run's final output as a document: opens in a side panel that also approves it to Knowledge. */
function OutputDocumentCard({
  output,
}: {
  output: NonNullable<GeneratedDocumentsProps["output"]>;
}) {
  const prepared = useMemo(() => prepareOutput(output.text), [output.text]);
  const [title, setTitle] = useState(output.defaultTitle || FALLBACK_TITLE);
  const [isRenamed, setIsRenamed] = useState(false);
  const [isSaved, setIsSaved] = useState(false);
  const [isOpen, setIsOpen] = useState(false);
  const run = output.run;
  const runId = run?.runId ?? "";
  const viewerId = useId();

  // Whether the run's document was approved to Knowledge (it survives a refresh), and its name.
  useEffect(() => {
    if (!runId) return undefined;
    const controller = new AbortController();
    fetchRunKnowledgeDocument(runId, controller.signal)
      .then((saved) => {
        if (saved && !controller.signal.aborted) {
          setIsSaved(true);
          setTitle(saved.title);
        }
      })
      // Not knowing is not an error: the document simply shows as not approved yet.
      .catch(() => undefined);
    return () => controller.abort();
  }, [runId]);

  return (
    <>
      <DocumentCard
        title={title}
        // A saved document keeps the name it was saved under.
        isTitleEditable={!isSaved}
        onTitleChange={(next) => {
          setTitle(next);
          setIsRenamed(true);
        }}
        details={[FORMAT_LABELS[prepared.format]]}
        status={
          isSaved
            ? { label: "Approved", tone: "success" }
            : { label: "Pending approval", tone: "neutral" }
        }
        onOpen={() => setIsOpen(true)}
      />
      {isOpen && (
        <Modal
          variant="drawer"
          drawerWidth={760}
          title={title}
          subtitle={<span id={viewerId}>{FORMAT_LABELS[prepared.format]}</span>}
          closeLabel="Close document"
          onClose={() => setIsOpen(false)}
          footerEnd={
            run ? (
              <ApproveToKnowledge
                run={run}
                placement="header"
                suggestedName={isRenamed ? title : ""}
                onSaved={(name) => {
                  setIsSaved(true);
                  setTitle(name);
                }}
              />
            ) : undefined
          }
        >
          <WorkflowOutput text={output.text} isResult />
        </Modal>
      )}
    </>
  );
}

/**
 * Everything a run generated, as cards in a responsive grid: its final output and any files.
 * Nothing is shown for a run that produced neither.
 */
export function GeneratedDocuments({ output, files, onDownloadArtifact }: GeneratedDocumentsProps) {
  if (!output && (!files || files.files.length === 0)) return null;
  return (
    <ul className={styles.grid} aria-label="Generated documents">
      {output && <OutputDocumentCard output={output} />}
      {files?.files.map((file) => (
        <DocumentCard
          key={file.id}
          title={getArtifactFileName(file)}
          details={[describeFileFormat(file)]}
          status={file.partial ? { label: "Partial", tone: "warning" } : null}
          onOpen={() => onDownloadArtifact(files.run, file)}
        />
      ))}
    </ul>
  );
}
