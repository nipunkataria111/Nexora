import { useState } from "react";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { Icon } from "../../../components/Icon";
import { SearchInput } from "../../../components/SearchInput";
import { SegmentedControl } from "../../../components/SegmentedControl";
import { SelectInput, type SelectOption } from "../../../components/SelectInput";
import { PageHeader } from "../../../layouts/AppShell/PageHeader";
import { useSkillLibrary, type SkillListView } from "../hooks/useSkillLibrary";
import { STATUS_FILTER_OPTIONS } from "../skillLabels";
import { AddSkillModal } from "./AddSkillModal";
import { SkillCards } from "./SkillCards";
import styles from "./SkillLibraryView.module.scss";
import { SkillsTable } from "./SkillsTable";

const LIST_VIEW_OPTIONS: readonly SelectOption<SkillListView>[] = [
  { value: "table", label: "Table" },
  { value: "cards", label: "Cards" },
];

interface SkillLibraryViewProps {
  breadcrumbTrail: readonly string[];
}

export function SkillLibraryView({ breadcrumbTrail }: SkillLibraryViewProps) {
  const library = useSkillLibrary();
  const [isAddOpen, setIsAddOpen] = useState(false);
  const emptyMessage =
    library.totalCount === 0
      ? "No skills yet. Add one to get started."
      : "No skills match your search or filters.";
  const listProps = {
    skills: library.visibleSkills,
    isLoading: library.isLoading,
    errorMessage: library.errorMessage,
    emptyMessage,
    onRetry: library.reloadList,
    busySkillId: library.busySkillId,
    onDuplicate: library.duplicate,
    onToggleStatus: library.toggleStatus,
    onDelete: library.requestDelete,
  };

  return (
    <>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title="Skill Library"
        description="Reusable skills that the active project's agents and workflows can call."
        actions={
          <Button variant="primary" leadingIcon="plus" onClick={() => setIsAddOpen(true)}>
            Add Skill
          </Button>
        }
      />

      <div className={styles.toolbar}>
        <SearchInput
          label="Search skills"
          placeholder="Search skills"
          value={library.searchText}
          className={styles.search}
          onChange={(event) => library.setSearchText(event.target.value)}
        />
        <div className={styles.filter}>
          <SelectInput
            aria-label="Filter by status"
            options={STATUS_FILTER_OPTIONS}
            value={library.statusFilter}
            onValueChange={library.setStatusFilter}
          />
        </div>
        <div className={styles.viewToggle}>
          <SegmentedControl
            label="View"
            options={LIST_VIEW_OPTIONS}
            value={library.listView}
            onValueChange={library.setListView}
          />
        </div>
      </div>

      <div className={styles.results}>
        {library.listView === "table" ? (
          <SkillsTable {...listProps} />
        ) : (
          <SkillCards {...listProps} />
        )}
      </div>

      <p className={styles.note}>
        <Icon name="info" size="lg" />
        Inactive skills stay in the library but cannot be run or newly assigned to agents.
      </p>

      {isAddOpen && (
        <AddSkillModal existingNames={library.existingNames} onClose={() => setIsAddOpen(false)} />
      )}

      {library.pendingDeletion && (
        <ConfirmDialog
          title="Delete skill?"
          message={`${library.pendingDeletion.name} will be removed from the Skill Library. This can't be undone.`}
          confirmLabel="Delete"
          cancelLabel="Cancel"
          closeLabel="Close"
          isConfirming={library.isDeleting}
          onConfirm={library.confirmDelete}
          onCancel={library.cancelDelete}
        />
      )}
    </>
  );
}
