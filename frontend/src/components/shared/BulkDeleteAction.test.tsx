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

vi.setConfig({ testTimeout: 20_000 });

const WAIT = { timeout: 8000 };

describe('BulkDeleteAction', () => {
  it('invalidates the entity-scoped query cache (not just the grid refetch) after a successful delete', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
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
