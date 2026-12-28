import { useMemo } from "react";
import { useAuthorization } from "../../authorization/useAuthorization";
import {
  DEFAULT_LANDING_ITEM_ID,
  NAVIGATION_GROUPS,
  NAVIGATION_ITEMS,
  type NavigationGroup,
} from "./navigation";

/**
 * The sidebar as the signed-in user may see it: no unauthorized or hidden items, no empty groups.
 */
export function useVisibleNavigationGroups(): NavigationGroup[] {
  const { can } = useAuthorization();
  return useMemo(
    () =>
      NAVIGATION_GROUPS.map((navigationGroup) => ({
        ...navigationGroup,
        items: navigationGroup.items.filter(
          (navigationItem) => !navigationItem.hiddenFromSidebar && can(navigationItem.access),
        ),
      })).filter((navigationGroup) => navigationGroup.items.length > 0),
    [can],
  );
}

/**
 * Where "/" and unknown URLs go: the preferred landing screen, else the first one listed. Hidden
 * items are never landed on; with nothing listed, the user is told no screens are available.
 */
export function useLandingPath(): string | null {
  const { can } = useAuthorization();
  return useMemo(() => {
    const allowedItems = NAVIGATION_ITEMS.filter(
      (navigationItem) => !navigationItem.hiddenFromSidebar && can(navigationItem.access),
    );
    const preferredItem = allowedItems.find((item) => item.id === DEFAULT_LANDING_ITEM_ID);
    return (preferredItem ?? allowedItems[0])?.path ?? null;
  }, [can]);
}
