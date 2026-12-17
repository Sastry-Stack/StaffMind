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
