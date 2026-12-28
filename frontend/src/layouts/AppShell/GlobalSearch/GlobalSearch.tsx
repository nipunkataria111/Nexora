import { useId, useState, type FormEvent } from "react";
import { Icon } from "../../../components/Icon";
import { toastShown } from "../../../features/notifications";
import { useAppDispatch } from "../../../store/hooks";
import styles from "./GlobalSearch.module.scss";

export const GLOBAL_SEARCH_UNAVAILABLE_MESSAGE =
  "Global search isn't available yet: the platform has no search service. Nothing was searched.";

/**
 * The top-bar search box (Figma 316:1471). The platform has no search endpoint yet (see
 * docs/backend-integration-gaps.md), so submitting says so instead of showing empty results.
 */
export function GlobalSearch() {
  const dispatch = useAppDispatch();
  const inputId = useId();
  const [query, setQuery] = useState("");

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!query.trim()) return;
    dispatch(toastShown(GLOBAL_SEARCH_UNAVAILABLE_MESSAGE, "error"));
  }

  return (
    <form className={styles.search} role="search" onSubmit={handleSubmit}>
      <label htmlFor={inputId} className={styles.label}>
        Search projects, documents, agents, records
      </label>
      <Icon name="search-field" size="md-plus" className={styles.icon} />
      <input
        id={inputId}
        type="search"
        className={styles.input}
        placeholder="Search projects, documents, agents, records…"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
      />
    </form>
  );
}
