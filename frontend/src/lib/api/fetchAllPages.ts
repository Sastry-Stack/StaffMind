export type PageFetcher<T> = (args: { page: number; page_size: number }) =>
  Promise<{ items?: T[]; total?: number } | T[]>;

export type AllPagesResult<T> = {
  items: T[];
  total: number;
  truncated: boolean;
};

const PAGE_SIZE = 200;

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

    if (batch.length < pageSize) break;
    if (items.length >= maxRows) {
      return { items: items.slice(0, maxRows), total: total || items.length, truncated: true };
    }
    page += 1;
  }
  return { items, total: total || items.length, truncated: false };
}
