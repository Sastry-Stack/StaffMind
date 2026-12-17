import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const post = vi.fn();

vi.mock('./client', () => ({
  api: { post: (...a: unknown[]) => post(...a) },
  unwrap: (p: unknown) => p,
  IMPORT_TIMEOUT_MS: 120_000,
  Paginated: {},
}));

import { BulkImport } from './endpoints';

beforeEach(() => vi.clearAllMocks());
afterEach(() => vi.restoreAllMocks());

describe('BulkImport.commitAll', () => {
  it('keeps committing until the server reports nothing remaining', async () => {
    post
      .mockResolvedValueOnce({ committed: 250, failed: 0, remaining: 250 })
      .mockResolvedValueOnce({ committed: 250, failed: 0, remaining: 100 })
      .mockResolvedValueOnce({ committed: 100, failed: 0, remaining: 0 });

    const result = await BulkImport.commitAll('job-1');

    expect(post).toHaveBeenCalledTimes(3);
    expect(result).toEqual({ committed: 600, failed: 0 });
  });

  it('sends the chunk size as a limit, so the request stays short', async () => {
    post.mockResolvedValue({ committed: 10, failed: 0, remaining: 0 });

    await BulkImport.commitAll('job-1', undefined, 250);

    const [url, body, config] = post.mock.calls[0] as [string, unknown, { params?: { limit?: number } }];
    expect(url).toBe('/bulk-import/jobs/job-1/commit');
    expect(body).toBeUndefined();
    expect(config.params).toEqual({ limit: 250 });
  });

  it('totals FAILED rows across chunks too', async () => {
    post
      .mockResolvedValueOnce({ committed: 8, failed: 2, remaining: 5 })
      .mockResolvedValueOnce({ committed: 4, failed: 1, remaining: 0 });

    const result = await BulkImport.commitAll('job-1');

    expect(result).toEqual({ committed: 12, failed: 3 });
  });

  it('reports progress as rows land', async () => {
    post
      .mockResolvedValueOnce({ committed: 250, failed: 0, remaining: 250 })
      .mockResolvedValueOnce({ committed: 200, failed: 50, remaining: 0 });
    const seen: Array<[number, number]> = [];

    await BulkImport.commitAll('job-1', (done, failed) => seen.push([done, failed]));

    expect(seen).toEqual([[250, 0], [500, 50]]);
  });

  it('stops when a chunk makes no progress, rather than spinning forever', async () => {
    post.mockResolvedValue({ committed: 0, failed: 0, remaining: 42 });

    const result = await BulkImport.commitAll('job-1');

    expect(post).toHaveBeenCalledTimes(1);
    expect(result).toEqual({ committed: 0, failed: 0 });
  });

  it('a single-chunk job is one request', async () => {
    post.mockResolvedValue({ committed: 12, failed: 0, remaining: 0 });

    const result = await BulkImport.commitAll('job-1');

    expect(post).toHaveBeenCalledTimes(1);
    expect(result).toEqual({ committed: 12, failed: 0 });
  });

  it('commit() alone still works and carries the long import timeout', async () => {
    post.mockResolvedValue({ committed: 3, failed: 0, remaining: 0 });

    await BulkImport.commit('job-1');

    const [, , config] = post.mock.calls[0] as [string, unknown, { timeout?: number; params?: unknown }];
    expect(config.timeout).toBe(120_000);
    expect(config.params).toBeUndefined();
  });
});
