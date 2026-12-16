/**
 * Found live (2026-07-09): bulk delete/restore on the Opportunities grid
 * left the page-level header count, filter chips, and Board (Kanban) view
 * stale — showing a soft-deleted deal as if it still existed — until a
 * full page reload. Root cause: BulkDeleteAction's `refetch` only refetches
 * the grid's OWN query (['opportunities','grid',...]); the page-level query
 * that drives the header/chips/Board (['opportunities','list']) is a
 * separate react-query cache entry that nothing ever invalidates.
 *
 * Same dual-query-key split exists for Leads/Accounts/Contacts — fixing the
 * ONE shared BulkDeleteAction fixes all four call sites at once.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Toaster } from 'sonner';
import { BulkDeleteAction } from './BulkDeleteAction';

const renderWithClient = (client: QueryClient, keys: string[] = ['opp-1']) => {
  render(
    <QueryClientProvider client={client}>
      <Toaster />
      <BulkDeleteAction
        keys={keys}
        clear={() => {}}
        refetch={() => {}}
        noun="opportunity"
        entityKey="opportunities"
        del={async (ids) => ({ affected: ids.length })}
        restore={async (ids) => ({ affected: ids.length })}
      />
    </QueryClientProvider>,
  );
};

// These wait on a shadcn dialog and a sonner toast to mount. Testing-library's
// 1s findBy default is tight for that under a loaded parallel suite, so the
// waits below are given explicit headroom — the assertions are unchanged.
vi.setConfig({ testTimeout: 20_000 });

const WAIT = { timeout: 8000 };

describe('BulkDeleteAction', () => {
  it('invalidates the entity-scoped query cache (not just the grid refetch) after a successful delete', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    // Simulates the page-level query that drives the header count / filter
    // chips / Board view — a SEPARATE cache entry from the grid's own query.
    client.setQueryData(['opportunities', 'list'], [{ id: 'opp-1' }, { id: 'opp-2' }]);
    const invalidateSpy = vi.spyOn(client, 'invalidateQueries');

    renderWithClient(client);

    fireEvent.click(screen.getByRole('button', { name: /delete/i }));
    const confirmButtons = await screen.findAllByRole('button', { name: /^delete$/i }, WAIT);
    fireEvent.click(confirmButtons[confirmButtons.length - 1]);

    await waitFor(() => {
      expect(invalidateSpy).toHaveBeenCalledWith(
        expect.objectContaining({ queryKey: ['opportunities'] }),
      );
    }, WAIT);
  });

  it('invalidates the entity-scoped query cache again after Undo restores the rows', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(['opportunities', 'list'], [{ id: 'opp-1' }]);
    const invalidateSpy = vi.spyOn(client, 'invalidateQueries');

    renderWithClient(client);

    fireEvent.click(screen.getByRole('button', { name: /delete/i }));
    const confirmButtons = await screen.findAllByRole('button', { name: /^delete$/i }, WAIT);
    fireEvent.click(confirmButtons[confirmButtons.length - 1]);

    const undoButton = await screen.findByRole('button', { name: /undo/i }, WAIT);
    invalidateSpy.mockClear();
    fireEvent.click(undoButton);

    await waitFor(() => {
      expect(invalidateSpy).toHaveBeenCalledWith(
        expect.objectContaining({ queryKey: ['opportunities'] }),
      );
    }, WAIT);
  });
});
