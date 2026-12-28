import { Button } from "../../../components/Button";
import { PageHeader } from "../../../layouts/AppShell/PageHeader";
import { useLlmConfigurationsPage } from "../hooks/useLlmConfigurationsPage";
import { DeleteLlmConfigurationDialog } from "./DeleteLlmConfigurationDialog";
import { LlmConfigurationDrawer } from "./LlmConfigurationDrawer";
import { LlmConfigurationFormModal } from "./LlmConfigurationFormModal";
import { LlmConfigurationTable } from "./LlmConfigurationTable";
import styles from "./LlmConfigurationsView.module.scss";

interface LlmConfigurationsViewProps {
  breadcrumbTrail: readonly string[];
}

export function LlmConfigurationsView({ breadcrumbTrail }: LlmConfigurationsViewProps) {
  const {
    summaries,
    isListLoading,
    listErrorMessage,
    reloadList,
    viewedConfigurationId,
    openView,
    closeView,
    formDialog,
    openCreate,
    openEdit,
    closeForm,
    pendingDeleteId,
    requestDelete,
    cancelDelete,
  } = useLlmConfigurationsPage();

  function handleDeleted(deletedId: string) {
    cancelDelete();
    if (viewedConfigurationId === deletedId) closeView();
  }

  return (
    <div className={styles.view}>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title="LLM Configuration"
        description="Manage how to connect to language model providers. Models are chosen per agent. Keys are never shown after saving."
        actions={
          <Button variant="primary" leadingIcon="plus" onClick={openCreate}>
            Add LLM Configuration
          </Button>
        }
      />

      <LlmConfigurationTable
        configurations={summaries}
        isLoading={isListLoading}
        errorMessage={listErrorMessage}
        onRetry={reloadList}
        onView={openView}
        onEdit={openEdit}
        onDelete={requestDelete}
      />

      {viewedConfigurationId && (
        <LlmConfigurationDrawer
          key={viewedConfigurationId}
          configurationId={viewedConfigurationId}
          onClose={closeView}
          onEdit={openEdit}
          onDelete={requestDelete}
        />
      )}

      {formDialog.mode !== "closed" && (
        <LlmConfigurationFormModal
          configurationId={formDialog.mode === "edit" ? formDialog.configurationId : null}
          onClose={closeForm}
        />
      )}

      {pendingDeleteId && (
        <DeleteLlmConfigurationDialog
          configurationId={pendingDeleteId}
          onCancel={cancelDelete}
          onDeleted={handleDeleted}
        />
      )}
    </div>
  );
}
