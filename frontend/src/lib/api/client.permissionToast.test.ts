/**
 * Found live (2026-07-11): a sales_rep clicking ordinary left-nav links
 * (Accounts / Leads / Opportunities) saw a scary "Permission denied" toast
 * on page load. Root cause: those grids fetch the org's user directory in
 * the background to populate an "Owner" filter facet, and correctly expect
 * a 403 for a rep (the directory is sales_manager+ gated, RD/V&R Closure
 * #2) — each call site already has its own silent `.catch(() => { /* owner
 * filter stays empty *\/ })`. But the GLOBAL axios response interceptor
 * fired the toast unconditionally on every 403, with no way for a caller
 * that already handles the gap gracefully to opt out — so the toast showed
 * regardless of the caller's own `.catch()`.
 *
 * Fix: an opt-in `suppressErrorToast` request-config flag, honored by the
 * extracted `handlePermissionDenied`. Callers that treat a 403 as an
 * anticipated, non-fatal degrade (not a real error) set the flag; every
 * other 403 (the overwhelming majority — a user hitting something they're
 * genuinely not allowed to do) keeps showing the toast exactly as before.
 */
import { describe, it, expect, vi } from 'vitest';
import type { AxiosError } from 'axios';
import { handlePermissionDenied, PermissionDeniedError } from './client';

const make403 = (suppressErrorToast?: boolean): AxiosError =>
  ({
    response: { status: 403, data: { detail: "Role 'sales_rep' not permitted to read the user directory." } },
    config: { url: '/users', headers: {}, suppressErrorToast },
    message: 'Request failed with status code 403',
    isAxiosError: true,
    toJSON: () => ({}),
  } as unknown as AxiosError);

describe('handlePermissionDenied', () => {
  it('shows the global toast by default (unsuppressed 403 — the common, genuine case)', async () => {
    const notify = vi.fn();
    const error = make403();

    await expect(handlePermissionDenied(error, notify)).rejects.toBeInstanceOf(PermissionDeniedError);

    expect(notify).toHaveBeenCalledTimes(1);
    expect(notify).toHaveBeenCalledWith('Permission denied', expect.objectContaining({
      description: expect.stringContaining('sales_rep'),
    }));
  });

  it('suppresses the toast when the caller opted out via suppressErrorToast', async () => {
    const notify = vi.fn();
    const error = make403(true);

    await expect(handlePermissionDenied(error, notify)).rejects.toBeInstanceOf(PermissionDeniedError);

    expect(notify).not.toHaveBeenCalled();
  });

  it('still rejects with a PermissionDeniedError carrying the real message even when suppressed — callers can still branch on it', async () => {
    const error = make403(true);

    await expect(handlePermissionDenied(error, vi.fn())).rejects.toThrow(/sales_rep/);
  });
});
