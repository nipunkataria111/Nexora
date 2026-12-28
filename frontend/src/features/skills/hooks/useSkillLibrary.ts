import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import type { SerializedAppError } from "../../../errors";
import { useDebouncedValue } from "../../../hooks/useDebouncedValue";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { ALL_FILTER_VALUE, nextToggleStatus, SKILL_STATUS_DISPLAY } from "../skillLabels";
import {
  copySkill,
  loadSkills,
  removeSkill,
  selectSkillListError,
  selectSkillListStatus,
  selectSkillSummaries,
  setSkillStatus,
} from "../store/skillsSlice";
import type { SkillSummary } from "../types";

const SEARCH_DEBOUNCE_MS = 250;
const PARAM_SEARCH = "q";
const PARAM_STATUS = "status";
const PARAM_VIEW = "view";

export type SkillListView = "table" | "cards";

interface ListFilters {
  statusFilter: string;
  listView: SkillListView;
}

function readFilters(searchParams: URLSearchParams): ListFilters {
  return {
    statusFilter: searchParams.get(PARAM_STATUS) ?? ALL_FILTER_VALUE,
    listView: searchParams.get(PARAM_VIEW) === "cards" ? "cards" : "table",
  };
}

export function useSkillLibrary() {
  const dispatch = useAppDispatch();
  const [searchParams, setSearchParams] = useSearchParams();
  const skills = useAppSelector(selectSkillSummaries);
  const listStatus = useAppSelector(selectSkillListStatus);
  const listError = useAppSelector(selectSkillListError);

  const [searchText, setSearchText] = useState(() => searchParams.get(PARAM_SEARCH) ?? "");
  const [filters, setFilters] = useState(() => readFilters(searchParams));
  const debouncedSearchText = useDebouncedValue(searchText, SEARCH_DEBOUNCE_MS);
  const { statusFilter, listView } = filters;
  const [busySkillId, setBusySkillId] = useState<string | null>(null);
  const [pendingDeletion, setPendingDeletion] = useState<SkillSummary | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);

  const reloadList = useCallback(() => {
    void dispatch(loadSkills());
  }, [dispatch]);

  // The Skill Library is global, so it doesn't wait for the active project.
  useEffect(() => {
    reloadList();
  }, [reloadList]);

  useEffect(() => {
    const nextParams = new URLSearchParams();
    const trimmedSearch = debouncedSearchText.trim();
    if (trimmedSearch) nextParams.set(PARAM_SEARCH, trimmedSearch);
    if (statusFilter !== ALL_FILTER_VALUE) nextParams.set(PARAM_STATUS, statusFilter);
    if (listView !== "table") nextParams.set(PARAM_VIEW, listView);
    if (nextParams.toString() !== searchParams.toString()) {
      setSearchParams(nextParams, { replace: true });
    }
  }, [debouncedSearchText, listView, searchParams, setSearchParams, statusFilter]);

  const visibleSkills = useMemo(() => {
    const normalizedQuery = debouncedSearchText.trim().toLowerCase();
    return skills.filter((skill) => {
      const matchesQuery =
        !normalizedQuery ||
        skill.name.toLowerCase().includes(normalizedQuery) ||
        skill.description.toLowerCase().includes(normalizedQuery);
      const matchesStatus = statusFilter === ALL_FILTER_VALUE || skill.status === statusFilter;
      return matchesQuery && matchesStatus;
    });
  }, [debouncedSearchText, skills, statusFilter]);

  function reportFailure(rejection: unknown) {
    const actionError = rejection as SerializedAppError;
    if (actionError.code !== "UNAUTHORIZED") dispatch(toastShown(actionError.message, "error"));
  }

  async function duplicate(skill: SkillSummary) {
    setBusySkillId(skill.id);
    try {
      const copiedSkill = await dispatch(copySkill(skill.id)).unwrap();
      dispatch(toastShown(`${copiedSkill.name} created as a draft.`, "success"));
    } catch (rejection) {
      reportFailure(rejection);
    } finally {
      setBusySkillId(null);
    }
  }

  async function toggleStatus(skill: SkillSummary) {
    setBusySkillId(skill.id);
    try {
      const status = nextToggleStatus(skill.status);
      const updatedSkill = await dispatch(setSkillStatus({ skillId: skill.id, status })).unwrap();
      const statusLabel = SKILL_STATUS_DISPLAY[status].label.toLowerCase();
      dispatch(toastShown(`${updatedSkill.name} is now ${statusLabel}.`, "success"));
    } catch (rejection) {
      reportFailure(rejection);
    } finally {
      setBusySkillId(null);
    }
  }

  async function confirmDelete() {
    if (!pendingDeletion) return;
    setIsDeleting(true);
    try {
      await dispatch(removeSkill(pendingDeletion.id)).unwrap();
      dispatch(toastShown(`${pendingDeletion.name} was deleted.`, "success"));
      setPendingDeletion(null);
    } catch (rejection) {
      reportFailure(rejection);
      setPendingDeletion(null);
    } finally {
      setIsDeleting(false);
    }
  }

  return {
    totalCount: skills.length,
    visibleSkills,
    isLoading: listStatus === "loading" || listStatus === "idle",
    errorMessage: listError?.message ?? null,
    reloadList,
    searchText,
    setSearchText,
    statusFilter,
    setStatusFilter: (nextStatus: string) =>
      setFilters((currentFilters) => ({ ...currentFilters, statusFilter: nextStatus })),
    listView,
    setListView: (nextView: SkillListView) =>
      setFilters((currentFilters) => ({ ...currentFilters, listView: nextView })),
    existingNames: skills.map((skill) => skill.name),
    busySkillId,
    duplicate: (skill: SkillSummary) => void duplicate(skill),
    toggleStatus: (skill: SkillSummary) => void toggleStatus(skill),
    pendingDeletion,
    requestDelete: setPendingDeletion,
    cancelDelete: () => setPendingDeletion(null),
    isDeleting,
    confirmDelete: () => void confirmDelete(),
  };
}
