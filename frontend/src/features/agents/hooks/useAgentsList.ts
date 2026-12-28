import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import { useDebouncedValue } from "../../../hooks/useDebouncedValue";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { ALL_FILTER_VALUE, type AgentListView } from "../agentLabels";
import {
  loadAgents,
  selectAgentListError,
  selectAgentListStatus,
  selectAgentSummaries,
} from "../store/agentsSlice";
import { useProjectReadyEffect } from "../../projects";
import { useNamedAgentSkills } from "./useNamedAgentSkills";

const SEARCH_DEBOUNCE_MS = 250;
const PARAM_SEARCH = "q";
const PARAM_STATUS = "status";
const PARAM_VIEW = "view";

interface ListFilters {
  statusFilter: string;
  listView: AgentListView;
}

function readFiltersFromParams(searchParams: URLSearchParams): ListFilters {
  return {
    statusFilter: searchParams.get(PARAM_STATUS) ?? ALL_FILTER_VALUE,
    listView: searchParams.get(PARAM_VIEW) === "cards" ? "cards" : "table",
  };
}

/**
 * Loads agents and owns the search and status filters and the Table-Cards view.
 * Component state is the source of truth; it is mirrored to the URL (one write per change)
 * so the view is shareable without racing concurrent URL updates.
 */
export function useAgentsList() {
  const dispatch = useAppDispatch();
  const [searchParams, setSearchParams] = useSearchParams();
  const storedAgents = useAppSelector(selectAgentSummaries);
  // Skill names come with each agent (`skillNames`); the Skill Library is read only for the rest.
  const nameSkills = useNamedAgentSkills(storedAgents.map((agent) => agent.skills));
  const agents = useMemo(
    () => storedAgents.map((agent) => ({ ...agent, skills: nameSkills(agent.skills) })),
    [nameSkills, storedAgents],
  );
  const listStatus = useAppSelector(selectAgentListStatus);
  const listError = useAppSelector(selectAgentListError);

  const [searchText, setSearchText] = useState(() => searchParams.get(PARAM_SEARCH) ?? "");
  const [filters, setFilters] = useState(() => readFiltersFromParams(searchParams));
  const debouncedSearchText = useDebouncedValue(searchText, SEARCH_DEBOUNCE_MS);
  const { statusFilter, listView } = filters;

  const reloadList = useCallback(() => {
    void dispatch(loadAgents());
  }, [dispatch]);

  // Waits for the project list on a reload, and reloads when the project changes.
  useProjectReadyEffect(reloadList);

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

  const visibleAgents = useMemo(() => {
    const normalizedQuery = debouncedSearchText.trim().toLowerCase();
    return agents.filter((agent) => {
      const matchesQuery =
        !normalizedQuery ||
        agent.name.toLowerCase().includes(normalizedQuery) ||
        agent.description.toLowerCase().includes(normalizedQuery);
      const matchesStatus = statusFilter === ALL_FILTER_VALUE || agent.status === statusFilter;
      return matchesQuery && matchesStatus;
    });
  }, [agents, debouncedSearchText, statusFilter]);

  return {
    totalCount: agents.length,
    visibleAgents,
    isLoading: listStatus === "loading" || listStatus === "idle",
    errorMessage: listError?.message ?? null,
    reloadList,
    searchText,
    setSearchText,
    statusFilter,
    setStatusFilter: (nextStatus: string) =>
      setFilters((currentFilters) => ({ ...currentFilters, statusFilter: nextStatus })),
    listView,
    setListView: (nextView: AgentListView) =>
      setFilters((currentFilters) => ({ ...currentFilters, listView: nextView })),
  };
}
