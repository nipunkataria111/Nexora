import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Badge } from "../components/Badge";
import { Button } from "../components/Button";
import { DataTable, type DataTableColumn } from "../components/DataTable";
import { FormField } from "../components/FormField";
import { IconButton } from "../components/IconButton";
import { Modal } from "../components/Modal";
import { TextArea } from "../components/TextArea";
import { TextInput } from "../components/TextInput";
import { useProjectScope } from "../features/projects";
import { IntegrationToolGroups } from "../features/tools/components/IntegrationToolGroups";
import {
  deleteTool,
  EMPTY_TOOL,
  fetchTools,
  saveTool,
  type ToolFormValues,
  type ToolRecord,
} from "../features/tools/toolsApi";
import { useAppSelector } from "../store/hooks";
import { selectProjectListStatus } from "../features/projects/store/projectsSlice";
import { PageHeader } from "../layouts/AppShell/PageHeader";
import { findNavigationItem } from "../layouts/AppShell/navigation";
import styles from "./ToolsPage.module.scss";

const trail = findNavigationItem("tools").breadcrumbTrail;

export default function ToolsPage() {
  const { projectId } = useProjectScope();
  const projectStatus = useAppSelector(selectProjectListStatus);
  const [tools, setTools] = useState<ToolRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<ToolRecord | null | undefined>(undefined);
  const [values, setValues] = useState<ToolFormValues>(EMPTY_TOOL);
  const [schemaText, setSchemaText] = useState(
    JSON.stringify(EMPTY_TOOL.parametersSchema, null, 2),
  );
  const [schemaError, setSchemaError] = useState("");
  const [saving, setSaving] = useState(false);

  const reload = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    try {
      setTools(await fetchTools(projectId));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Couldn't load tools.");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    if (projectStatus !== "idle" && projectStatus !== "loading") void reload();
  }, [projectStatus, reload]);

  const restTools = tools.filter((tool) => !tool.integration);

  function openEditor(tool?: ToolRecord) {
    const next = tool ? { ...tool } : { ...EMPTY_TOOL };
    setValues(next);
    setSchemaText(JSON.stringify(next.parametersSchema, null, 2));
    setSchemaError("");
    setEditing(tool ?? null);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!projectId) return;
    let parametersSchema: unknown;
    try {
      parametersSchema = JSON.parse(schemaText);
      setSchemaError("");
    } catch {
      setSchemaError("Enter a valid JSON schema.");
      return;
    }
    setSaving(true);
    try {
      const saved = await saveTool(projectId, { ...values, parametersSchema }, editing?.id);
      setTools((current) =>
        editing
          ? current.map((tool) => (tool.id === saved.id ? saved : tool))
          : [...current, saved],
      );
      setEditing(undefined);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Couldn't save the tool.");
    } finally {
      setSaving(false);
    }
  }

  const columns: DataTableColumn<ToolRecord>[] = [
    {
      id: "name",
      header: "Tool",
      renderCell: (tool) => (
        <>
          <strong>{tool.name}</strong>
          <br />
          <span>{tool.description}</span>
        </>
      ),
    },
    { id: "kind", header: "Kind", renderCell: (tool) => tool.kind || "—" },
    { id: "target", header: "Target", renderCell: (tool) => tool.target || "—" },
    {
      id: "status",
      header: "Status",
      renderCell: (tool) => (
        <Badge tone={tool.enabled ? "success" : "neutral"}>
          {tool.enabled ? "Enabled" : "Disabled"}
        </Badge>
      ),
    },
    {
      id: "actions",
      header: "Actions",
      renderCell: (tool) => (
        <>
          <IconButton icon="edit" label={`Edit ${tool.name}`} onClick={() => openEditor(tool)} />
          <IconButton
            icon="trash-danger"
            label={`Delete ${tool.name}`}
            onClick={async () => {
              if (projectId && window.confirm(`Delete ${tool.name}?`)) {
                try {
                  await deleteTool(projectId, tool.id);
                  setTools((list) => list.filter((item) => item.id !== tool.id));
                } catch (cause) {
                  setError(cause instanceof Error ? cause.message : "Couldn't delete the tool.");
                }
              }
            }}
          />
        </>
      ),
    },
  ];

  return (
    <>
      <PageHeader
        breadcrumbTrail={trail}
        title="Tools"
        description="Manage project tools that agents and workflows can call."
        actions={
          <Button
            variant="primary"
            leadingIcon="plus"
            disabled={!projectId}
            onClick={() => openEditor()}
          >
            Add Tool
          </Button>
        }
      />
      {!projectId && projectStatus !== "idle" && projectStatus !== "loading" ? (
        <p>Select a project in the top bar to manage its tools.</p>
      ) : null}
      <DataTable
        caption="Tools"
        columns={columns}
        rows={restTools}
        getRowKey={(tool) => tool.id}
        isLoading={loading || projectStatus === "idle" || projectStatus === "loading"}
        loadingMessage="Loading tools…"
        emptyMessage={
          tools.length > 0
            ? "No REST tools. Integration tools are listed below."
            : "No tools configured for this project yet."
        }
        errorMessage={error}
        retryLabel="Try again"
        onRetry={() => void reload()}
      />
      <IntegrationToolGroups tools={tools} />
      {editing !== undefined && (
        <Modal
          title={editing ? "Edit tool" : "Create tool"}
          closeLabel="Close"
          onClose={() => setEditing(undefined)}
          footerEnd={
            <>
              <Button onClick={() => setEditing(undefined)} disabled={saving}>
                Cancel
              </Button>
              <Button type="submit" form="tool-form" variant="primary" isLoading={saving}>
                {editing ? "Save changes" : "Create tool"}
              </Button>
            </>
          }
        >
          <form id="tool-form" onSubmit={submit} className={styles.form}>
            <FormField label="Name" isRequired>
              {(props) => (
                <TextInput
                  {...props}
                  required
                  value={values.name}
                  onChange={(event) => setValues({ ...values, name: event.target.value })}
                />
              )}
            </FormField>
            <FormField label="Description">
              {(props) => (
                <TextArea
                  {...props}
                  rows={2}
                  value={values.description}
                  onChange={(event) => setValues({ ...values, description: event.target.value })}
                />
              )}
            </FormField>
            <FormField label="Kind" isRequired>
              {(props) => (
                <TextInput
                  {...props}
                  required
                  placeholder="http"
                  value={values.kind}
                  onChange={(event) => setValues({ ...values, kind: event.target.value })}
                />
              )}
            </FormField>
            <FormField label="Target" isRequired>
              {(props) => (
                <TextInput
                  {...props}
                  required
                  placeholder="https://…"
                  value={values.target}
                  onChange={(event) => setValues({ ...values, target: event.target.value })}
                />
              )}
            </FormField>
            <FormField label="Parameters schema (JSON)" errorMessage={schemaError}>
              {(props) => (
                <TextArea
                  {...props}
                  rows={6}
                  value={schemaText}
                  onChange={(event) => setSchemaText(event.target.value)}
                />
              )}
            </FormField>
            <FormField label="Effect">
              {(props) => (
                <TextInput
                  {...props}
                  value={values.effect}
                  onChange={(event) => setValues({ ...values, effect: event.target.value })}
                />
              )}
            </FormField>
            <FormField label="Shaping">
              {(props) => (
                <TextArea
                  {...props}
                  rows={2}
                  value={values.shaping}
                  onChange={(event) => setValues({ ...values, shaping: event.target.value })}
                />
              )}
            </FormField>
            <FormField label="Credential key">
              {(props) => (
                <TextInput
                  {...props}
                  value={values.credentialKey}
                  onChange={(event) => setValues({ ...values, credentialKey: event.target.value })}
                />
              )}
            </FormField>
            <div className={styles.numberFields}>
              {(["timeoutSeconds", "maxRetries", "retryBaseDelaySeconds"] as const).map((key) => (
                <FormField key={key} label={key}>
                  {(props) => (
                    <TextInput
                      {...props}
                      type="number"
                      min="0"
                      value={values[key]}
                      onChange={(event) =>
                        setValues({ ...values, [key]: Number(event.target.value) })
                      }
                    />
                  )}
                </FormField>
              ))}
            </div>
            {(["enabled", "isIdempotent", "requiresApproval"] as const).map((key) => (
              <label key={key}>
                <input
                  type="checkbox"
                  checked={values[key]}
                  onChange={(event) => setValues({ ...values, [key]: event.target.checked })}
                />{" "}
                {key === "isIdempotent"
                  ? "Idempotent"
                  : key === "requiresApproval"
                    ? "Requires approval"
                    : "Enabled"}
              </label>
            ))}
          </form>
        </Modal>
      )}
    </>
  );
}
