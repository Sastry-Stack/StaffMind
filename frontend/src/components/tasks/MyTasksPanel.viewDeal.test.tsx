import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'u1', role: 'sales_rep' } }),
}));
vi.mock('@/lib/api/endpoints', () => ({
  Activities: {
    actionItems: vi.fn(),
    completeActionItem: vi.fn(),
    reopenActionItem: vi.fn(),
    rescheduleActionItem: vi.fn(),
    createActionItem: vi.fn(),
  },
}));
vi.mock('@/components/pickers', () => ({
  LeadPicker: () => null,
  OpportunityPicker: () => null,
}));

import { MyTasksPanel } from './MyTasksPanel';
import { Activities } from '@/lib/api/endpoints';

const api = Activities as unknown as Record<string, ReturnType<typeof vi.fn>>;

const TASK = {
  id: 't1',
  description: 'Need to follow up with customer on next week 4th august',
  due_date: '2026-07-04',
  opportunity_id: 'opp-1',
  lead_id: null,
  status: 'open',
};

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.actionItems.mockResolvedValue({ items: [TASK] });
});

describe('MyTasksPanel — View deal link', () => {
  it('hides the link when the panel is already scoped to that same deal', async () => {
    render(
      <MemoryRouter initialEntries={['/deals/opp-1']}>
        <MyTasksPanel opportunityId="opp-1" />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText(/Need to follow up/)).toBeInTheDocument());
    expect(screen.queryByRole('link', { name: /view deal/i })).toBeNull();
  });

  it('shows the link on unscoped surfaces (Activities / Today), pointing at the deal', async () => {
    render(
      <MemoryRouter initialEntries={['/activities']}>
        <MyTasksPanel />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText(/Need to follow up/)).toBeInTheDocument());
    const link = screen.getByRole('link', { name: /view deal/i });
    expect(link).toHaveAttribute('href', '/deals/opp-1');
  });

  it('offers a visible, labelled Done action — never an icon-only mystery', async () => {
    render(
      <MemoryRouter>
        <MyTasksPanel opportunityId="opp-1" />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText(/Need to follow up/)).toBeInTheDocument());
    expect(screen.getByRole('button', { name: /done/i })).toBeInTheDocument();
  });
});
