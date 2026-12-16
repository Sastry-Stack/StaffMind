import { describe, it, expect, vi } from 'vitest';

import { fetchAllPages } from './fetchAllPages';

const server = (n: number, pageSize = 200) =>
  vi.fn(async ({ page, page_size }: { page: number; page_size: number }) => {
    const start = (page - 1) * page_size;
    return { items: Array.from({ length: Math.max(0, Math.min(page_size, n - start)) },
      (_, i) => start + i), total: n };
  });

describe('fetchAllPages', () => {
  it('reads the whole population, not the first page', async () => {
    // The bug: analytics computed from 200 of 732 rows.
    const f = server(732);
    const out = await fetchAllPages<number>(f);
    expect(out.items).toHaveLength(732);
    expect(out.total).toBe(732);
    expect(out.truncated).toBe(false);
    expect(f).toHaveBeenCalledTimes(4);   // 200+200+200+132
  });

  it('stops on a short page without needing a total', async () => {
    const f = vi.fn(async ({ page }: { page: number }) =>
      (page === 1 ? Array.from({ length: 200 }, (_, i) => i) : [1, 2, 3]));
    const out = await fetchAllPages<number>(f);
    expect(out.items).toHaveLength(203);
    expect(f).toHaveBeenCalledTimes(2);
  });

  it('makes exactly one request when everything fits', async () => {
    const f = server(12);
    expect((await fetchAllPages<number>(f)).items).toHaveLength(12);
    expect(f).toHaveBeenCalledTimes(1);
  });

  it('is bounded, and SAYS so rather than pretending it read everything', async () => {
    // A very large org must not fire hundreds of requests — and the caller has
    // to be able to tell the user it is showing part of the book.
    const out = await fetchAllPages<number>(server(5000), { maxRows: 600 });
    expect(out.items).toHaveLength(600);
    expect(out.truncated).toBe(true);
    expect(out.total).toBe(5000);
  });

  it('handles an empty list', async () => {
    const out = await fetchAllPages<number>(server(0));
    expect(out.items).toEqual([]);
    expect(out.truncated).toBe(false);
  });
});
