/**
 * MyTasksPanel in Talent Solutions mode (2026-12-11, migration 0118).
 *
 * "Add next step" attaches a task to a Lead, Opportunity, Account or Contact,
 * each picker listing Staffing records only, and each task names what it is
 * attached to with a link to that record. Services keeps its Deal / Lead
 * choice - the control at the bottom.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const actionItems = vi.fn();
const createActionItem = vi.fn();

vi.mock('@/lib/api/endpoints', () => ({
  Activities: {
    actionItems: (...a: unknown[]) => actionItems(...a),
    createActionItem: (...a: unknown[]) => createActionItem(...a),
    completeActionItem: vi.fn(), reopenActionItem: vi.fn(), rescheduleActionItem: vi.fn(),
  },
}));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u1', role: 'account_manager' } }) }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
// Each picker is a plain button that "picks" a fixed id, named by its kind.
vi.mock('@/components/pickers', () => {
  const fake = (kind: string) => ({ onChange }: { onChange: (id: string) => void }) =>
    <button type="button" data-testid={`picker-${kind}`} onClick={() => onChange(`${kind}-1`)}>pick {kind}</button>;
  return {
    StaffingLeadPicker: fake('staffing-lead'),
    StaffingOpportunityPicker: fake('staffing-opportunity'),
    AccountPicker: fake('account'),
    AnyContactPicker: fake('any-contact'),
    LeadPicker: fake('lead'),
    OpportunityPicker: fake('opportunity'),
  };
});

import { MyTasksPanel } from './MyTasksPanel';

const TASK = {
  id: 't1', description: 'Send the shortlist', due_date: null, status: 'open',
  opportunity_id: null, lead_id: null, requirement_id: 'req-1', account_id: null, contact_id: null,
  anchor_kind: 'requirement', anchor_label: 'QA Engineer (REQ-0042)',
};

const draw = (staffing: boolean) => render(
  <MemoryRouter><MyTasksPanel staffing={staffing} /></MemoryRouter>,
);

beforeEach(() => {
  actionItems.mockReset().mockResolvedValue({ items: [TASK], total: 1 });
  createActionItem.mockReset().mockResolvedValue({ id: 't2' });
});

describe('MyTasksPanel - Talent Solutions', () => {
  it('names what each task is attached to and links to it', async () => {
    draw(true);
    const anchor = await screen.findByTestId('task-anchor');
    expect(anchor).toHaveTextContent('Opportunity · QA Engineer (REQ-0042)');
    expect(anchor).toHaveAttribute('href', '/requirements?requirement_id=req-1');
  });

  it('offers Lead, Opportunity, Account and Contact - each with a Staffing picker', async () => {
    draw(true);
    await screen.findByText('Send the shortlist');
    fireEvent.click(screen.getByRole('button', { name: /Add next step/ }));
    const kinds = within(screen.getByTestId('task-anchor-kind'));
    expect(kinds.getAllByRole('button').map((b) => b.textContent)).toEqual(['Lead', 'Opportunity', 'Account', 'Contact']);
    expect(screen.getByTestId('picker-staffing-lead')).toBeInTheDocument();
    fireEvent.click(kinds.getByRole('button', { name: 'Opportunity' }));
    expect(screen.getByTestId('picker-staffing-opportunity')).toBeInTheDocument();
    fireEvent.click(kinds.getByRole('button', { name: 'Contact' }));
    expect(screen.getByTestId('picker-any-contact')).toBeInTheDocument();
    // Never the Services pickers.
    expect(screen.queryByTestId('picker-opportunity')).toBeNull();
    expect(screen.queryByTestId('picker-lead')).toBeNull();
  });

  it('saves the task with the link of the kind picked', async () => {
    draw(true);
    await screen.findByText('Send the shortlist');
    fireEvent.click(screen.getByRole('button', { name: /Add next step/ }));
    fireEvent.change(screen.getByPlaceholderText('What needs to happen next?'), { target: { value: 'Call back' } });
    fireEvent.click(within(screen.getByTestId('task-anchor-kind')).getByRole('button', { name: 'Account' }));
    fireEvent.click(screen.getByTestId('picker-account'));
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    await waitFor(() => expect(createActionItem).toHaveBeenCalledTimes(1));
    const body = createActionItem.mock.calls[0][0] as Record<string, unknown>;
    expect(body).toMatchObject({ description: 'Call back', account_id: 'account-1' });
    expect(body).not.toHaveProperty('opportunity_id');
  });

  it('refuses to save without a record picked, on the picker', async () => {
    draw(true);
    await screen.findByText('Send the shortlist');
    fireEvent.click(screen.getByRole('button', { name: /Add next step/ }));
    fireEvent.change(screen.getByPlaceholderText('What needs to happen next?'), { target: { value: 'Call back' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Pick the lead'));
    expect(createActionItem).not.toHaveBeenCalled();
  });

  it('the control: Services keeps its Deal / Lead choice', async () => {
    draw(false);
    await screen.findByText('Send the shortlist');
    fireEvent.click(screen.getByRole('button', { name: /Add next step/ }));
    expect(screen.queryByTestId('task-anchor-kind')).toBeNull();
    expect(screen.getByRole('button', { name: 'deal' })).toBeInTheDocument();
    expect(screen.getByTestId('picker-opportunity')).toBeInTheDocument();
  });
});
