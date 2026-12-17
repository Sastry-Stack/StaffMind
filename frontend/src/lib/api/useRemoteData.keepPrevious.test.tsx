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

    expect(result.current.status).toBe('ok');
    expect((result.current as { data: { label: string } }).data.label)
      .toBe('all regions');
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

    expect(result.current.status).toBe('loading');
  });
});
