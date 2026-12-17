import { describe, it, expect, vi, beforeEach } from 'vitest';

const listMock = vi.fn();

vi.mock('@/lib/api/endpoints', () => ({
  Activities: { list: (...args: unknown[]) => listMock(...args) },
}));

vi.mock('@/lib/api/adapters', () => ({
  unwrapList: (d: unknown) =>
    ((d as { items?: unknown[] })?.items ?? []) as unknown[],
  toActivity: (x: unknown) => x,
}));

const { fetchAllActivities } = await import('./Activities');

const page = (n: number, total: number) => ({
  items: Array.from({ length: n }, (_, i) => ({ id: `a${i}` })),
  total,
});

beforeEach(() => listMock.mockReset());

describe('Activities loads every row, not the first page', () => {
  it('asks the server with `limit` — the param the endpoint actually has', async () => {
    listMock.mockResolvedValueOnce(page(3, 3));
    await fetchAllActivities();
    const sent = listMock.mock.calls[0][0] as Record<string, unknown>;
    expect(sent).toHaveProperty('limit');
    expect(sent).not.toHaveProperty('page_size');
  });

  it('never asks for more than the server allows in one request', async () => {
    listMock.mockResolvedValueOnce(page(3, 3));
    await fetchAllActivities();
    const sent = listMock.mock.calls[0][0] as { limit: number };
    expect(sent.limit).toBeLessThanOrEqual(200);
  });

  it('keeps paging until it has every row', async () => {
    listMock
      .mockResolvedValueOnce(page(200, 450))
      .mockResolvedValueOnce(page(200, 450))
      .mockResolvedValueOnce(page(50, 450));
    const { rows, truncated } = await fetchAllActivities();
    expect(rows).toHaveLength(450);
    expect(truncated).toBe(false);
    expect(listMock).toHaveBeenCalledTimes(3);
  });

  it('advances the offset instead of refetching page one forever', async () => {
    listMock
      .mockResolvedValueOnce(page(200, 250))
      .mockResolvedValueOnce(page(50, 250));
    await fetchAllActivities();
    const offsets = listMock.mock.calls.map((c) => (c[0] as { offset: number }).offset);
    expect(offsets).toEqual([0, 200]);
  });

  it('stops after one request when the first page is the whole set', async () => {
    listMock.mockResolvedValueOnce(page(12, 12));
    const { rows } = await fetchAllActivities();
    expect(rows).toHaveLength(12);
    expect(listMock).toHaveBeenCalledTimes(1);
  });

  it('stops on a short page even when `total` is missing', async () => {
    listMock.mockResolvedValueOnce({ items: [{ id: 'a' }] });
    const { rows, truncated } = await fetchAllActivities();
    expect(rows).toHaveLength(1);
    expect(truncated).toBe(false);
    expect(listMock).toHaveBeenCalledTimes(1);
  });

  it('reports truncation rather than presenting a prefix as the whole set', async () => {
    listMock.mockResolvedValue(page(200, 999999));
    const { rows, truncated } = await fetchAllActivities();
    expect(truncated).toBe(true);
    expect(rows.length).toBeGreaterThanOrEqual(5000);
  });

  it('returns an empty set cleanly, without a second request', async () => {
    listMock.mockResolvedValueOnce({ items: [], total: 0 });
    const { rows, truncated } = await fetchAllActivities();
    expect(rows).toHaveLength(0);
    expect(truncated).toBe(false);
    expect(listMock).toHaveBeenCalledTimes(1);
  });
});
