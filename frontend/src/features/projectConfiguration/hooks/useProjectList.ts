import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import type { SelectOption } from "../../../components/SelectInput";
import { useDebouncedValue } from "../../../hooks/useDebouncedValue";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { ALL_FILTER_VALUE } from "../projectLabels";
import {
  loadProjectSummaries,
  selectProjectListError,
  selectProjectListStatus,
  selectProjectSummaries,
} from "../store/projectConfigurationSlice";

/** Rows per page (Figma 170:5167: "1–8 of 9 · Page 1 of 2"). */
export const PROJECTS_PAGE_SIZE = 8;
const SEARCH_DEBOUNCE_MS = 250;
const PARAM_SEARCH = "q";
const PARAM_DOMAIN = "domain";
const PARAM_STATUS = "status";
const PARAM_PAGE = "page";

interface ListFilters {
  domainFilter: string;
  statusFilter: string;
  pageNumber: number;
}

function readFilters(searchParams: URLSearchParams): ListFilters {
  const requestedPage = Number(searchParams.get(PARAM_PAGE));
  return {
    domainFilter: searchParams.get(PARAM_DOMAIN) ?? ALL_FILTER_VALUE,
    statusFilter: searchParams.get(PARAM_STATUS) ?? ALL_FILTER_VALUE,
    pageNumber: Number.isInteger(requestedPage) && requestedPage > 1 ? requestedPage : 1,
  };
}

/** Loads projects and owns search, domain/status filters and pagination (all in the URL). */
export function useProjectList() {
  const dispatch = useAppDispatch();
  const [searchParams, setSearchParams] = useSearchParams();
  const projects = useAppSelector(selectProjectSummaries);
  const accessTestProfile = useAppSelector((state) => state.authorization.accessTestProfile);
  const visibleToPreview = useMemo(
    () =>
      accessTestProfile?.kind === "project-role"
        ? projects.filter((project) => project.id === accessTestProfile.projectId)
        : projects,
    [accessTestProfile, projects],
  );
  const listStatus = useAppSelector(selectProjectListStatus);
  const listError = useAppSelector(selectProjectListError);

  const [searchText, setSearchText] = useState(() => searchParams.get(PARAM_SEARCH) ?? "");
  const [filters, setFilters] = useState(() => readFilters(searchParams));
  const debouncedSearchText = useDebouncedValue(searchText, SEARCH_DEBOUNCE_MS);
  const { domainFilter, statusFilter, pageNumber } = filters;

  const reloadList = useCallback(() => {
    void dispatch(loadProjectSummaries());
  }, [dispatch]);

  useEffect(() => {
    reloadList();
  }, [reloadList]);

  useEffect(() => {
    const nextParams = new URLSearchParams();
    const trimmedSearch = debouncedSearchText.trim();
    if (trimmedSearch) nextParams.set(PARAM_SEARCH, trimmedSearch);
    if (domainFilter !== ALL_FILTER_VALUE) nextParams.set(PARAM_DOMAIN, domainFilter);
    if (statusFilter !== ALL_FILTER_VALUE) nextParams.set(PARAM_STATUS, statusFilter);
    if (pageNumber > 1) nextParams.set(PARAM_PAGE, String(pageNumber));
    if (nextParams.toString() !== searchParams.toString()) {
      setSearchParams(nextParams, { replace: true });
    }
  }, [debouncedSearchText, domainFilter, pageNumber, searchParams, setSearchParams, statusFilter]);

  const domainFilterOptions = useMemo<SelectOption<string>[]>(() => {
    const domainNames = [...new Set(visibleToPreview.map((project) => project.domainName))]
      .filter(Boolean)
      .sort();
    return [
      { value: ALL_FILTER_VALUE, label: "Domain: All" },
      ...domainNames.map((domainName) => ({ value: domainName, label: domainName })),
    ];
  }, [visibleToPreview]);

  const matchingProjects = useMemo(() => {
    const normalizedQuery = debouncedSearchText.trim().toLowerCase();
    return visibleToPreview.filter((project) => {
      const matchesQuery =
        !normalizedQuery ||
        project.name.toLowerCase().includes(normalizedQuery) ||
        project.tenantName.toLowerCase().includes(normalizedQuery);
      const matchesDomain =
        domainFilter === ALL_FILTER_VALUE || project.domainName === domainFilter;
      const matchesStatus = statusFilter === ALL_FILTER_VALUE || project.status === statusFilter;
      return matchesQuery && matchesDomain && matchesStatus;
    });
  }, [debouncedSearchText, domainFilter, visibleToPreview, statusFilter]);

  const pageCount = Math.max(1, Math.ceil(matchingProjects.length / PROJECTS_PAGE_SIZE));
  const currentPage = Math.min(pageNumber, pageCount);
  const firstRowIndex = (currentPage - 1) * PROJECTS_PAGE_SIZE;
  const visibleProjects = matchingProjects.slice(firstRowIndex, firstRowIndex + PROJECTS_PAGE_SIZE);

  // Any filter change starts again from the first page.
  function updateFilters(changes: Partial<Omit<ListFilters, "pageNumber">>) {
    setFilters((currentFilters) => ({ ...currentFilters, ...changes, pageNumber: 1 }));
  }

  return {
    totalCount: projects.length,
    matchingCount: matchingProjects.length,
    visibleProjects,
    isLoading: listStatus === "loading" || listStatus === "idle",
    errorMessage: listError?.message ?? null,
    reloadList,
    searchText,
    setSearchText: (nextText: string) => {
      setSearchText(nextText);
      setFilters((currentFilters) => ({ ...currentFilters, pageNumber: 1 }));
    },
    domainFilter,
    setDomainFilter: (nextDomain: string) => updateFilters({ domainFilter: nextDomain }),
    domainFilterOptions,
    statusFilter,
    setStatusFilter: (nextStatus: string) => updateFilters({ statusFilter: nextStatus }),
    currentPage,
    pageCount,
    firstRowNumber: matchingProjects.length === 0 ? 0 : firstRowIndex + 1,
    lastRowNumber: firstRowIndex + visibleProjects.length,
    goToPage: (nextPage: number) =>
      setFilters((currentFilters) => ({ ...currentFilters, pageNumber: nextPage })),
  };
}
