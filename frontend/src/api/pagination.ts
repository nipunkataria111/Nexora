import { asArray, asString, isObject } from "../utils/guards";
import { apiRequest } from "./apiClient";

const PAGE_LIMIT = 200;
/** A safety stop against a server that keeps returning a cursor. */
const MAX_PAGES = 100;

/** Every item of a cursor-paged list: `{ items, page: { limit, nextCursor } }`. */
export async function fetchAllItems(path: string, signal?: AbortSignal): Promise<unknown[]> {
  const items: unknown[] = [];
  const separator = path.includes("?") ? "&" : "?";
  let cursor = "";
  for (let pageIndex = 0; pageIndex < MAX_PAGES; pageIndex += 1) {
    const next = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
    const payload = await apiRequest(`${path}${separator}limit=${PAGE_LIMIT}${next}`, { signal });
    if (!isObject(payload)) break;
    items.push(...asArray(payload.items));
    cursor = isObject(payload.page) ? asString(payload.page.nextCursor) : "";
    if (!cursor) break;
  }
  return items;
}
