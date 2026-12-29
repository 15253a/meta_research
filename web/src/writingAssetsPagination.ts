import type { ResearchAssetItem, ResearchAssetsView } from "./api";

/**
 * Merge a parent polling snapshot (always page 1) into the paginated writing inventory.
 * Appended pages are preserved in exact order whenever scope & inventory_revision match,
 * while genuine scope switches or inventory_revision changes reset cleanly.
 */
export function mergeWritingAssetsInventory(
  current: ResearchAssetsView,
  incoming: ResearchAssetsView,
  scopeChanged: boolean,
): ResearchAssetsView {
  if (scopeChanged) return incoming;
  if (
    typeof current.revision === "number" &&
    typeof incoming.revision === "number" &&
    incoming.revision < current.revision
  ) {
    return current;
  }
  if (current.inventory_revision !== incoming.inventory_revision) {
    return incoming;
  }
  const merged = new Map<string, ResearchAssetItem>();
  for (const item of incoming.items) {
    merged.set(item.version_ref, item);
  }
  for (const item of current.items) {
    if (!merged.has(item.version_ref)) {
      merged.set(item.version_ref, item);
    }
  }
  const mergedItems = [...merged.values()];
  const hasAppendedPages = current.items.length > incoming.items.length;
  const totalCount = typeof incoming.total_count === "number" ? incoming.total_count : current.total_count;
  const hasMore = hasAppendedPages
    ? current.has_more && (typeof totalCount !== "number" || mergedItems.length < totalCount)
    : incoming.has_more;
  return {
    ...incoming,
    offset: incoming.offset,
    items: mergedItems,
    has_more: hasMore,
  };
}

/**
 * Append a paginated page response ONLY when request revision, current state revision,
 * and response revision all match — preventing cross-revision page splicing or offset deadlocks
 * regardless of whether parent polling or the page request resolves first.
 */
export function appendWritingAssetsPage(
  current: ResearchAssetsView,
  next: ResearchAssetsView,
  requestInventoryRevision: ResearchAssetsView["inventory_revision"],
): ResearchAssetsView {
  if (
    current.inventory_revision !== requestInventoryRevision ||
    next.inventory_revision !== requestInventoryRevision
  ) {
    return current;
  }
  const items = new Map<string, ResearchAssetItem>(
    current.items.map((item) => [item.version_ref, item]),
  );
  for (const item of next.items) {
    items.set(item.version_ref, item);
  }
  return { ...next, offset: current.offset, items: [...items.values()] };
}
