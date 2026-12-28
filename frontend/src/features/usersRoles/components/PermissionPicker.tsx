import { useMemo, useState } from "react";
import { Button } from "../../../components/Button";
import { Checkbox } from "../../../components/Checkbox";
import { SearchInput } from "../../../components/SearchInput";
import {
  getPermissionLabel,
  groupPermissionsByCategory,
  matchesPermissionSearch,
} from "../permissionModel";
import type { Permission } from "../types";
import { SelectedPermissionsSummary } from "./SelectedPermissionsSummary";
import styles from "./PermissionPicker.module.scss";

interface PermissionPickerProps {
  catalogue: readonly Permission[];
  selectedIds: readonly string[];
  disabled: boolean;
  errorMessage?: string;
  onChange: (permissionIds: string[]) => void;
}

/** Choose a role's permissions from the catalogue, grouped by the backend's categories. */
export function PermissionPicker({
  catalogue,
  selectedIds,
  disabled,
  errorMessage,
  onChange,
}: PermissionPickerProps) {
  const [searchText, setSearchText] = useState("");
  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);
  const visible = useMemo(
    () => catalogue.filter((permission) => matchesPermissionSearch(permission, searchText)),
    [catalogue, searchText],
  );
  const groups = useMemo(() => groupPermissionsByCategory(visible), [visible]);
  const selected = useMemo(
    () => catalogue.filter((permission) => selectedSet.has(permission.id)),
    [catalogue, selectedSet],
  );

  function setMany(permissions: readonly Permission[], isSelected: boolean) {
    const changedIds = new Set(permissions.map((permission) => permission.id));
    onChange(
      isSelected
        ? [
            ...selectedIds,
            ...[...changedIds].filter((permissionId) => !selectedSet.has(permissionId)),
          ]
        : selectedIds.filter((permissionId) => !changedIds.has(permissionId)),
    );
  }

  if (catalogue.length === 0) {
    return <p className={styles.empty}>The backend has no permissions to choose from yet.</p>;
  }

  return (
    <div className={styles.picker}>
      <SelectedPermissionsSummary selected={selected} totalCount={catalogue.length} />
      {errorMessage && (
        <p className={styles.error} role="alert">
          {errorMessage}
        </p>
      )}

      <div className={styles.controls}>
        <SearchInput
          label="Search permissions"
          placeholder="Search permissions"
          value={searchText}
          onChange={(event) => setSearchText(event.target.value)}
        />
        <Button
          size="sm"
          disabled={disabled || visible.length === 0}
          onClick={() => setMany(visible, true)}
        >
          Select all shown
        </Button>
        <Button
          size="sm"
          disabled={disabled || selectedIds.length === 0}
          onClick={() => onChange([])}
        >
          Clear selection
        </Button>
      </div>

      <div className={styles.groups}>
        {groups.length === 0 && <p className={styles.empty}>No permissions match your search.</p>}
        {groups.map((group) => {
          const selectedInGroup = group.permissions.filter((permission) =>
            selectedSet.has(permission.id),
          ).length;
          const isEveryoneSelected = selectedInGroup === group.permissions.length;
          return (
            <fieldset key={group.category} className={styles.group}>
              <legend className={styles.groupLegend}>
                {group.category}
                <span className={styles.groupCount}>
                  {`${selectedInGroup} of ${group.permissions.length} selected`}
                </span>
              </legend>
              <Checkbox
                label={`Select all in ${group.category}`}
                checked={isEveryoneSelected}
                disabled={disabled}
                onCheckedChange={(isChecked) => setMany(group.permissions, isChecked)}
              />
              <div className={styles.items}>
                {group.permissions.map((permission) => (
                  <Checkbox
                    key={permission.id}
                    label={getPermissionLabel(permission)}
                    description={
                      [permission.code, permission.description]
                        .filter((text) => text && text !== getPermissionLabel(permission))
                        .join(" · ") || undefined
                    }
                    checked={selectedSet.has(permission.id)}
                    disabled={disabled}
                    onCheckedChange={(isChecked) => setMany([permission], isChecked)}
                  />
                ))}
              </div>
            </fieldset>
          );
        })}
      </div>
    </div>
  );
}
