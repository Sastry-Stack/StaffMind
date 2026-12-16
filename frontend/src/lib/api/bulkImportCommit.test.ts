/**
 * `BulkImport.commitAll` — the chunked commit loop.
 *
 * WHY THIS FILE EXISTS. The loop shipped calling `BulkImportApi.commit(...)`
 * from inside the object literal, and this module exports it as `BulkImport` —
 * only the CALLERS alias it (`import { BulkImport as BulkImportApi }`). So the
 * identifier did not exist at runtime and the user got
 * `BulkImportApi is not defined` at the moment they pressed Commit on 3,042
 * contacts.
 *
 * `tsc --noEmit` exits 0 on it, so the type checker is not the guard here — a
 * test that actually RUNS the loop is. Everything below would have failed on
 * that reference before the first assertion.
 *
 * The behaviour it protects:
 *   • it loops until the server says nothing remains, so no single request has
 *     to outlive an HTTP timeout (a commit costs ~12-18 ms/row, so 3,000 rows
 *     is ~50 s against a 15 s client timeout);
 *   • it totals committed and failed across chunks, not just the last one;
 *   • it reports progress, because a silent minute reads as a hang;
 *   • it cannot spin forever if the server stops making progress.
 */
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
    // Totalled across chunks — reporting only the last one would tell the user
    // 100 rows arrived when 600 did.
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

    // A per-row failure does not stop the import, so the count has to survive
    // the loop — otherwise "3 rows failed" silently becomes "1".
    expect(result).toEqual({ committed: 12, failed: 3 });
  });

  it('reports progress as rows land', async () => {
    post
      .mockResolvedValueOnce({ committed: 250, failed: 0, remaining: 250 })
      .mockResolvedValueOnce({ committed: 200, failed: 50, remaining: 0 });
    const seen: Array<[number, number]> = [];

    await BulkImport.commitAll('job-1', (done, failed) => seen.push([done, failed]));

    // Progress counts every row DEALT WITH, not just the successes — a bar
    // that stalls at 250 of 500 while the failures accumulate looks stuck.
    expect(seen).toEqual([[250, 0], [500, 50]]);
  });

  it('stops when a chunk makes no progress, rather than spinning forever', async () => {
    // A server that keeps claiming rows remain while committing none would
    // otherwise loop until the tab dies.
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
    // 15 s is right for a page load and wrong for staging a spreadsheet.
    expect(config.timeout).toBe(120_000);
    // No limit passed means no `limit` param — the server then commits the lot,
    // which is what every existing caller and script expects.
    expect(config.params).toBeUndefined();
  });
});
