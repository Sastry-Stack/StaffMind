/**
 * "View deal →" must only render when it actually goes somewhere.
 *
 * Found live: on the Deal Workspace the panel is scoped to ONE deal
 * (opportunityId prop), so every task's deal IS the page the user is on.
 * The link navigated to the same URL — a React Router same-location no-op —
 * and "did nothing", which users reasonably reported as a broken link.
 *
 * Also pins the explicit [✓ Done] action (the previous control was a bare
 * hollow circle whose meaning lived in a tooltip).
 */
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
// The pickers pull their own endpoints; not under test here.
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
    // Same-page link = a control that visibly does nothing. Don't offer it.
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
