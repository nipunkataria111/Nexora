import { useActionAccess, requireAction, requireAnyOf } from "../../../authorization";
import { Button } from "../../../components/Button";
import { PageHeader } from "../../../layouts/AppShell/PageHeader";
import { useIntegrationsPage } from "../hooks/useIntegrationsPage";
import { useMicrosoftSignInReturn } from "../hooks/useMicrosoftSignInReturn";
import type { Integration } from "../types";
import { CredentialModal } from "./CredentialModal";
import { IntegrationConfirmDialog } from "./IntegrationConfirmDialog";
import { IntegrationDetail } from "./IntegrationDetail";
import { IntegrationFormModal } from "./IntegrationFormModal";
import { IntegrationTable } from "./IntegrationTable";
import styles from "./IntegrationsView.module.scss";

interface IntegrationsViewProps {
  breadcrumbTrail: readonly string[];
}

export function IntegrationsView({ breadcrumbTrail }: IntegrationsViewProps) {
  const {
    projectId,
    integrations,
    isListLoading,
    listErrorMessage,
    reload,
    descriptor,
    selected,
    select,
    dialog,
    openDialog,
    closeDialog,
  } = useIntegrationsPage();
  useMicrosoftSignInReturn();
  const manage = useActionAccess(
    requireAnyOf(requireAction("tool.create"), requireAction("tool.update")),
  );
  const secrets = useActionAccess(requireAction("secret.manage"));
  const execute = useActionAccess(requireAction("tool.execute"));
  const dialogTarget =
    "integrationId" in dialog
      ? (integrations.find((integration) => integration.id === dialog.integrationId) ?? null)
      : null;

  function handleSaved(saved: Integration) {
    const isNew = dialog.kind === "create";
    select(saved.id);
    const needsCredential = isNew && saved.problem === "credential_unavailable";
    if (needsCredential && execute.isAllowed) {
      openDialog({ kind: "credential", integrationId: saved.id });
    } else closeDialog();
  }

  return (
    <div className={styles.view}>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title="Integrations"
        description="Connect MCP servers, review the tools they offer, and connect your own account to the ones that need it."
        actions={
          <Button
            variant="primary"
            leadingIcon="plus"
            {...manage.buttonProps}
            disabled={!manage.isAllowed || !projectId || !descriptor}
            onClick={() => openDialog({ kind: "create" })}
          >
            Add Integration
          </Button>
        }
      />

      <IntegrationTable
        integrations={integrations}
        selectedId={selected?.id ?? ""}
        isLoading={isListLoading}
        errorMessage={listErrorMessage}
        canManage={manage.isAllowed}
        onRetry={reload}
        onView={select}
        onEdit={(integrationId) => openDialog({ kind: "edit", integrationId })}
        onDelete={(integrationId) => openDialog({ kind: "delete", integrationId })}
      />

      {selected && descriptor && (
        <IntegrationDetail
          key={selected.id}
          integration={selected}
          descriptor={descriptor}
          canManage={manage.isAllowed}
          canManageSecrets={secrets.isAllowed}
          canConnectAccount={execute.isAllowed}
          onConnectAccount={() => openDialog({ kind: "credential", integrationId: selected.id })}
          onDisconnectAccount={() =>
            openDialog({ kind: "disconnectAccount", integrationId: selected.id })
          }
          onDisconnect={() => openDialog({ kind: "disconnect", integrationId: selected.id })}
          onClose={() => select("")}
        />
      )}

      {descriptor && (dialog.kind === "create" || (dialog.kind === "edit" && dialogTarget)) && (
        <IntegrationFormModal
          existing={dialogTarget}
          descriptor={descriptor}
          onSaved={handleSaved}
          onClose={closeDialog}
        />
      )}
      {descriptor && dialog.kind === "credential" && dialogTarget && (
        <CredentialModal
          integration={dialogTarget}
          descriptor={descriptor}
          shouldTest={manage.isAllowed}
          onClose={closeDialog}
        />
      )}
      {(dialog.kind === "delete" ||
        dialog.kind === "disconnect" ||
        dialog.kind === "disconnectAccount") &&
        dialogTarget && (
          <IntegrationConfirmDialog
            action={dialog.kind}
            integration={dialogTarget}
            onClose={closeDialog}
            onDeleted={() => {
              if (selected?.id === dialogTarget.id) select("");
            }}
          />
        )}
    </div>
  );
}
