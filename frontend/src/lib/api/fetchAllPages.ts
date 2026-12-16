/**
 * Load an entire list by walking the server's pages.
 *
 * WHY THIS EXISTS. The analytics drawers computed every KPI, chart and
 * breakdown from a single `page_size: 200` fetch — the server's hard maximum.
 * On a 732-lead book that meant "233 new this quarter" beside charts built from
 * 200 rows, and a status deck that stopped at 200. The numbers were not
 * approximate, they were the first page.
 *
 * Why not aggregate server-side instead? The drawers slice by owner, region,
 * source, status and month, with the user toggling those filters live. Moving
 * that to SQL means reimplementing a dozen cross-tabs and keeping them in step
 * with the client versions forever — two implementations of one answer, which
 * is the duplication CLAUDE.md rule 12 warns about. Reading the population once
 * keeps ONE implementation and makes it correct.
 *
 * This is NOT the pattern the deleted `exportAllPages` used. That one assembled
 * a FILE in the browser, which could not be audited (R-12), so exports moved
 * server-side. Analytics only draws on screen: nothing leaves, nothing to audit.
 *
 * BOUNDED, and honest at the boundary. `maxRows` caps the walk so a very large
 * org cannot fire hundreds of requests; when the cap is hit the caller gets
 * `truncated: true` and the true `total`, so the UI can SAY it is showing part
 * of the book instead of quietly implying otherwise.
 */
export type PageFetcher<T> = (args: { page: number; page_size: number }) =>
  Promise<{ items?: T[]; total?: number } | T[]>;

export type AllPagesResult<T> = {
  items: T[];
  /** Server-reported total, when the endpoint provides one. */
  total: number;
  /** True when `maxRows` stopped the walk before the end. */
  truncated: boolean;
};

const PAGE_SIZE = 200;   // the server's hard maximum (le=200)

export async function fetchAllPages<T>(
  fetchPage: PageFetcher<T>,
  { maxRows = 10_000, pageSize = PAGE_SIZE }: { maxRows?: number; pageSize?: number } = {},
): Promise<AllPagesResult<T>> {
  const items: T[] = [];
  let total = 0;
  let page = 1;

  for (;;) {
    const resp = await fetchPage({ page, page_size: pageSize });
    const batch = Array.isArray(resp) ? resp : (resp.items ?? []);
    if (!Array.isArray(resp) && typeof resp.total === 'number') total = resp.total;
    items.push(...batch);

    // Stop on a short page: the last page is the only one smaller than asked
    // for, so this needs no `total` and works on endpoints that omit it.
    if (batch.length < pageSize) break;
    if (items.length >= maxRows) {
      return { items: items.slice(0, maxRows), total: total || items.length, truncated: true };
    }
    page += 1;
  }
  return { items, total: total || items.length, truncated: false };
}
