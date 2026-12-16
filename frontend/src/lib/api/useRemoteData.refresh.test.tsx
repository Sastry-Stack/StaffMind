/**
 * A Refresh control needs `refreshing`, not `status === 'loading'`.
 *
 * Found live: the Today page's refresh button "did nothing". It DID refetch —
 * but react-query's `isLoading` is true only on the FIRST load, so during a
 * manual refetch the state stays 'ok', the spinner (bound to
 * `status === 'loading'`) never moved, and an unchanged queue looked identical.
 * Indistinguishable from broken.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor, act } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { useRemoteData } from './useRemoteData';

const wrapper = ({ children }: { children: ReactNode }) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
};

let fetcher: ReturnType<typeof vi.fn>;
beforeEach(() => { fetcher = vi.fn().mockResolvedValue({ items: [1] }); });

describe('useRemoteData — refresh feedback', () => {
  it('reports refreshing during a MANUAL refetch, while status stays ok', async () => {
    const { result } = renderHook(() => useRemoteData(['k1'], fetcher), { wrapper });
    await waitFor(() => expect(result.current.status).toBe('ok'));
    expect(result.current.refreshing).toBe(false);

    // Hold the second call open so we can observe the in-flight window.
    let release!: (v: unknown) => void;
    fetcher.mockReturnValueOnce(new Promise((r) => { release = r; }));
    act(() => { void result.current.retry(); });

    // THE regression: status is still 'ok', so only `refreshing` can drive a
    // spinner. If this is ever false the button looks dead again.
    await waitFor(() => expect(result.current.refreshing).toBe(true));
    expect(result.current.status).toBe('ok');

    await act(async () => { release({ items: [1, 2] }); });
    await waitFor(() => expect(result.current.refreshing).toBe(false));
  });

  it('retry resolves, so a caller can await it and confirm completion', async () => {
    const { result } = renderHook(() => useRemoteData(['k2'], fetcher), { wrapper });
    await waitFor(() => expect(result.current.status).toBe('ok'));
    await act(async () => { await expect(result.current.retry()).resolves.toBeDefined(); });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('exposes refreshing in every state, including the initial load', async () => {
    const { result } = renderHook(() => useRemoteData(['k3'], fetcher), { wrapper });
    expect(result.current.status).toBe('loading');
    expect(typeof result.current.refreshing).toBe('boolean');
    await waitFor(() => expect(result.current.status).toBe('ok'));
  });
});
