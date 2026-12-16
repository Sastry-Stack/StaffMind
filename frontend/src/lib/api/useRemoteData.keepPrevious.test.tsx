/**
 * Tombstone for the opt-in `keepPrevious` option.
 *
 * The defect it exists to prevent: when a query key encodes a FILTER the user
 * just changed, dropping to `status: 'loading'` swaps the whole page body for a
 * short skeleton. The document collapses from tall to short and the browser
 * clamps scroll to 0 — so clicking a row far down a table throws you back to the
 * top, away from the result of your own click.
 *
 * It is OPT-IN because it changes what a page shows mid-flight: the previous
 * filter's numbers stay on screen. Any caller that sets it has to surface
 * `refreshing`, or one filter's figures sit silently under another's label.
 */
import { describe, it, expect, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { useRemoteData } from './useRemoteData';

const wrapper = ({ children }: { children: ReactNode }) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
};

describe('useRemoteData — keepPrevious', () => {
  it('holds the previous payload instead of dropping to loading', async () => {
    const fetcher = vi.fn()
      .mockResolvedValueOnce({ label: 'all regions' })
      .mockImplementationOnce(
        () => new Promise((r) => setTimeout(() => r({ label: 'EMEA' }), 50)),
      );

    const { result, rerender } = renderHook(
      ({ region }: { region: string }) =>
        useRemoteData(['cockpit', region], fetcher, { keepPrevious: true }),
      { wrapper, initialProps: { region: 'all' } },
    );

    await waitFor(() => expect(result.current.status).toBe('ok'));

    rerender({ region: 'emea' });

    // THE contract: a new key does not blank the page. Status stays 'ok' and
    // the previous data is still rendered, so nothing collapses and the scroll
    // position survives.
    expect(result.current.status).toBe('ok');
    expect((result.current as { data: { label: string } }).data.label)
      .toBe('all regions');
    // ...and it says it is working, so the stale window is never silent.
    expect(result.current.refreshing).toBe(true);

    await waitFor(() =>
      expect((result.current as { data: { label: string } }).data.label).toBe('EMEA'),
    );
    expect(result.current.refreshing).toBe(false);
  });

  it('is OFF by default — no other page changes behaviour', async () => {
    const fetcher = vi.fn()
      .mockResolvedValueOnce({ label: 'first' })
      .mockImplementationOnce(
        () => new Promise((r) => setTimeout(() => r({ label: 'second' }), 50)),
      );

    const { result, rerender } = renderHook(
      ({ k }: { k: string }) => useRemoteData(['plain', k], fetcher),
      { wrapper, initialProps: { k: 'a' } },
    );

    await waitFor(() => expect(result.current.status).toBe('ok'));

    rerender({ k: 'b' });

    // Unchanged for the 38 other call sites: a new key still shows the
    // skeleton. Opting everyone in is a separate, deliberate decision.
    expect(result.current.status).toBe('loading');
  });
});
