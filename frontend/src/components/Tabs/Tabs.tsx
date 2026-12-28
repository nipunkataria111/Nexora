import type { KeyboardEvent, ReactNode } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import styles from "./Tabs.module.scss";

export interface TabDefinition<TTabId extends string> {
  id: TTabId;
  label: string;
  /** Optional small count rendered after the label (e.g. Activity 2). */
  count?: number;
}

interface TabsProps<TTabId extends string> {
  label: string;
  /** Prefix used to link each tab to its panel via aria-controls. */
  idPrefix: string;
  tabs: readonly TabDefinition<TTabId>[];
  activeTabId: TTabId;
  onTabChange: (tabId: TTabId) => void;
  children: ReactNode;
}

/** WAI-ARIA tabs: Left/Right/Home/End move between tabs; the active panel follows the tab list. */
export function Tabs<TTabId extends string>({
  label,
  idPrefix,
  tabs,
  activeTabId,
  onTabChange,
  children,
}: TabsProps<TTabId>) {
  function focusTab(tabId: TTabId) {
    onTabChange(tabId);
    document.getElementById(`${idPrefix}-tab-${tabId}`)?.focus();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    const currentIndex = tabs.findIndex((tab) => tab.id === activeTabId);
    const keyToIndex: Record<string, number> = {
      ArrowRight: (currentIndex + 1) % tabs.length,
      ArrowLeft: (currentIndex - 1 + tabs.length) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    };
    const nextIndex = keyToIndex[event.key];
    if (nextIndex === undefined) return;
    event.preventDefault();
    focusTab(tabs[nextIndex].id);
  }

  return (
    <div>
      <div role="tablist" aria-label={label} className={styles.tabList}>
        {tabs.map((tab) => {
          const isActive = tab.id === activeTabId;
          return (
            <button
              key={tab.id}
              id={`${idPrefix}-tab-${tab.id}`}
              type="button"
              role="tab"
              aria-selected={isActive}
              aria-controls={`${idPrefix}-panel-${tab.id}`}
              tabIndex={isActive ? 0 : -1}
              className={joinClassNames(styles.tab, isActive && styles.activeTab)}
              onClick={() => onTabChange(tab.id)}
              onKeyDown={handleKeyDown}
            >
              {tab.label}
              {tab.count !== undefined && <span className={styles.count}>{tab.count}</span>}
            </button>
          );
        })}
      </div>
      <div
        role="tabpanel"
        id={`${idPrefix}-panel-${activeTabId}`}
        aria-labelledby={`${idPrefix}-tab-${activeTabId}`}
        tabIndex={0}
        className={styles.panel}
      >
        {children}
      </div>
    </div>
  );
}
