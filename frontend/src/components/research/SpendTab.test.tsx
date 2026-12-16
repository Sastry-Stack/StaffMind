import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const spend = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => {
  const real = await orig<typeof import('@/lib/api/endpoints')>();
  return { ...real, Research: { ...real.Research, spend: (p: unknown) => spend(p) } };
});
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u1', role: 'exec' } }) }));
vi.mock('@/components/shared/ExportMenu', () => ({
  ExportMenu: ({ dataset, params }: { dataset: string; params: Record<string, unknown> }) => (
    <span data-testid="export">{`${dataset} ${JSON.stringify(params)}`}</span>
  ),
}));

import { SpendTab } from './SpendTab';

const page = (rows: unknown[]) => ({ rows, total: rows.length, page: 1, page_size: 20 });

describe('SpendTab', () => {
  beforeEach(() => { spend.mockReset(); localStorage.clear(); });

  it('reads the three cuts from the server and exports the one on screen', async () => {
    spend.mockImplementation(({ cut }: { cut: string }) => Promise.resolve(
      cut === 'company' ? page([{ subject_id: 's1', name: 'Orinoco Foods', in_staffmind: true, by_service: { exa: 1.9, claude: 1.2 }, total: 3.1 }])
      : cut === 'agent' ? page([{ agent: 'researcher', total: 31.6 }])
      : page([{ service: 'sec', total: 0 }]),
    ));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><SpendTab /></MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByText(/counts toward cost of acquisition/)).toBeInTheDocument();
    expect(await screen.findByText('Orinoco Foods')).toBeInTheDocument();
    expect(screen.getByText('Exa $1.90 · Claude $1.20')).toBeInTheDocument();
    expect(screen.getByTestId('export')).toHaveTextContent('research-spend {"cut":"company","days":30}');
    expect(spend).toHaveBeenLastCalledWith({ cut: 'company', days: 30, page: 1, page_size: 20 });

    fireEvent.click(screen.getByRole('button', { name: 'By agent' }));
    expect(await screen.findByText('Researcher')).toBeInTheDocument();
    expect(screen.getByTestId('export')).toHaveTextContent('"cut":"agent"');

    fireEvent.click(screen.getByRole('button', { name: 'By service' }));
    expect(await screen.findByText('SEC EDGAR')).toBeInTheDocument();
    await waitFor(() => expect(spend).toHaveBeenLastCalledWith({ cut: 'service', days: 30, page: 1, page_size: 20 }));
  });
});
