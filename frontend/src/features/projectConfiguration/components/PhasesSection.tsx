import { useState } from "react";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { Panel } from "../../../components/Panel";
import { StatusMessage } from "../../../components/StatusMessage";
import { useProjectPhases } from "../hooks/useProjectPhases";
import { useWorkflowChoices } from "../hooks/useWorkflowChoices";
import { CONFIGURE_SECTIONS } from "../projectRoutes";
import { AddPhaseModal } from "./AddPhaseModal";
import { PhaseDetails } from "./PhaseDetails";
import { PhaseGraph } from "./PhaseGraph";
import styles from "./PhasesSection.module.scss";

/** Configure section: the project's phases as a graph, with a panel for the chosen one. */
export function PhasesSection({ projectId }: { projectId: string }) {
  const phasesState = useProjectPhases(projectId);
  const workflows = useWorkflowChoices(projectId);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [isAdding, setIsAdding] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const { plan, isSaving } = phasesState;
  const phases = plan?.phases ?? [];
  const isEditable = plan?.editable ?? false;
  const selected = phases.find((phase) => phase.id === selectedId) ?? null;
  const deleting = phases.find((phase) => phase.id === deletingId) ?? null;
  const section = CONFIGURE_SECTIONS.find((candidate) => candidate.id === "phases");

  async function confirmDelete() {
    if (!deleting) return;
    if (await phasesState.removePhase(deleting)) setSelectedId(null);
    setDeletingId(null);
  }

  return (
    <Panel
      title={section?.label ?? ""}
      subtitle={section?.description}
      headerActions={
        isEditable ? (
          <Button size="sm" leadingIcon="plus" onClick={() => setIsAdding(true)}>
            Add phase
          </Button>
        ) : null
      }
    >
      {phasesState.isLoading ? (
        <StatusMessage tone="loading" message="Loading phases…" />
      ) : phasesState.errorMessage ? (
        <StatusMessage
          tone="error"
          message={phasesState.errorMessage}
          retryLabel="Try again"
          onRetry={phasesState.reload}
        />
      ) : phases.length === 0 ? (
        <p className={styles.empty}>No phases yet.</p>
      ) : (
        <div className={styles.designer}>
          <PhaseGraph
            phases={phases}
            selectedId={selectedId}
            canReorder={isEditable && !isSaving}
            onSelect={setSelectedId}
            onMove={(phaseId, toIndex) => void phasesState.movePhase(phaseId, toIndex)}
          />
          {selected ? (
            <PhaseDetails
              // Drafts restart from the stored values whenever the phase itself changes.
              key={`${selected.id}-${selected.rowVersion}`}
              projectId={projectId}
              phase={selected}
              phases={phases}
              workflows={workflows}
              onSetWorkflows={(ids) => void phasesState.setWorkflows(selected, ids)}
              isEditable={isEditable}
              isSaving={isSaving}
              onSave={(changes) => phasesState.savePhase(selected, changes)}
              onMove={(toIndex) => void phasesState.movePhase(selected.id, toIndex)}
              onDelete={() => setDeletingId(selected.id)}
              onClose={() => setSelectedId(null)}
            />
          ) : (
            <p className={styles.hint}>Select a phase to see its details.</p>
          )}
        </div>
      )}

      {isAdding && (
        <AddPhaseModal
          projectId={projectId}
          phases={phases}
          isSaving={isSaving}
          onAdd={phasesState.addPhase}
          onClose={() => setIsAdding(false)}
        />
      )}
      {deleting && (
        <ConfirmDialog
          title="Delete phase?"
          message={`${deleting.name} is removed. Its workflows stay, but belong to no phase. Phases that followed it follow what it followed.`}
          confirmLabel="Delete"
          cancelLabel="Cancel"
          closeLabel="Close"
          isConfirming={isSaving}
          onConfirm={() => void confirmDelete()}
          onCancel={() => setDeletingId(null)}
        />
      )}
    </Panel>
  );
}
