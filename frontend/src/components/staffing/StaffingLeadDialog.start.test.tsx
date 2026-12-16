/**
 * Where a new lead STARTS (0115, 2026-12-10) - an exclusive choice on the
 * New lead form, each branch asking only for what it needs (CLAUDE.md rule
 * 11): an account; a contact at an account; an account + its hiring manager;
 * or something new, whose company is created here with the ONE Staffing
 * account dialog (rule 12). Refusals go through the field guard, and the
 * payload names the branch.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const toastError = vi.fn();
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: (...a: unknown[]) => toastError(...a), message: vi.fn() } }));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u1', role: 'account_manager' } }) }));

const createLead = vi.fn();
const createAccount = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Staffing: { createLead: (...a: unknown[]) => createLead(...a), moneyPreview: vi.fn().mockResolvedValue({ rows: [] }) },
  Accounts: { create: (...a: unknown[]) => createAccount(...a), update: vi.fn() },
  Contacts: { create: vi.fn(), update: vi.fn() },
}));
vi.mock('@/components/pickers', () => ({
  AccountPicker: ({ value, onChange, disabled }: { value: string; onChange: (id: string) => void; disabled?: boolean }) => (
    <select data-testid="picker-account" value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      <option value="">—</option><option value="a1">Acme</option><option value="a-new">Brand New Co</option>
    </select>
  ),
  ContactPicker: ({ value, onChange }: { value: string; onChange: (id: string) => void }) => (
    <select data-testid="picker-contact" value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">—</option><option value="c2">Kevin Shaw</option>
    </select>
  ),
  IndustryTypePicker: () => null,
  RegionPicker: () => null,
}));
vi.mock('./staffingShared', async (orig) => ({
  ...(await orig<typeof import('./staffingShared')>()),
  HiringManagerPicker: ({ value, onChange }: { value: string; onChange: (id: string) => void }) => (
    <select data-testid="picker-hm" value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">—</option><option value="hm1">Dana Brooks</option>
    </select>
  ),
  StaffingOwnerPicker: () => null,
}));
vi.mock('./staffingMoney', async (orig) => ({
  ...(await orig<typeof import('./staffingMoney')>()),
  useMoneyPreview: () => null,
}));

import { StaffingLeadDialog } from './StaffingForms';

const draw = () => render(
  <QueryClientProvider client={new QueryClient()}>
    <StaffingLeadDialog open onClose={vi.fn()} onSaved={vi.fn()} />
  </QueryClientProvider>,
);

const fill = () => {
  fireEvent.change(screen.getByPlaceholderText('e.g. Mainframe modernization'), { target: { value: 'Cloud team' } });
  fireEvent.change(screen.getByDisplayValue('Select type…'), { target: { value: 'tm_consulting' } });
  fireEvent.change(screen.getByDisplayValue('How did we hear?'), { target: { value: 'sales_outreach' } });
};
const save = () => fireEvent.click(screen.getByRole('button', { name: 'Create lead' }));

beforeEach(() => {
  createLead.mockReset().mockResolvedValue({ id: 'l1', subject: 'Cloud team' });
  toastError.mockReset();
});

describe('New lead — where it starts', () => {
  it('asks where the lead starts before anything else, and shows no account until it knows', async () => {
    draw();
    fill();
    expect(screen.queryByTestId('picker-account')).toBeNull();
    save();
    await waitFor(() => expect(toastError).toHaveBeenCalledWith('Say where this lead starts.'));
    expect(createLead).not.toHaveBeenCalled();
  });

  it('a contact start needs the contact, hides the hiring manager, and sends the contact', async () => {
    draw();
    fill();
    fireEvent.click(screen.getByTestId('lead-start-contact'));
    expect(screen.queryByTestId('picker-hm')).toBeNull();
    fireEvent.change(screen.getByTestId('picker-account'), { target: { value: 'a1' } });
    save();
    await waitFor(() => expect(toastError).toHaveBeenCalledWith('Pick the contact this lead starts from.'));
    fireEvent.change(screen.getByTestId('picker-contact'), { target: { value: 'c2' } });
    save();
    await waitFor(() => expect(createLead).toHaveBeenCalledWith(expect.objectContaining({
      lead_start: 'contact', account_id: 'a1', contact_id: 'c2', hiring_manager_contact_id: null,
    })));
  });

  it('account + hiring manager makes the hiring manager required', async () => {
    draw();
    fill();
    fireEvent.click(screen.getByTestId('lead-start-account_hm'));
    fireEvent.change(screen.getByTestId('picker-account'), { target: { value: 'a1' } });
    save();
    await waitFor(() => expect(toastError).toHaveBeenCalledWith('Pick the hiring manager.'));
    fireEvent.change(screen.getByTestId('picker-hm'), { target: { value: 'hm1' } });
    save();
    await waitFor(() => expect(createLead).toHaveBeenCalledWith(expect.objectContaining({
      lead_start: 'account_hm', hiring_manager_contact_id: 'hm1', contact_id: null,
    })));
  });

  it('an account start needs only the account', async () => {
    draw();
    fill();
    fireEvent.click(screen.getByTestId('lead-start-account'));
    fireEvent.change(screen.getByTestId('picker-account'), { target: { value: 'a1' } });
    save();
    await waitFor(() => expect(createLead).toHaveBeenCalledWith(expect.objectContaining({
      lead_start: 'account', account_id: 'a1', hiring_manager_contact_id: null,
    })));
  });

  it('something new creates the company here instead of picking one', async () => {
    draw();
    fill();
    fireEvent.click(screen.getByTestId('lead-start-new_company'));
    expect(screen.queryByTestId('picker-account')).toBeNull();
    save();
    await waitFor(() => expect(toastError).toHaveBeenCalledWith('Add the new company.'));
    fireEvent.click(screen.getByTestId('lead-new-company'));
    expect(await screen.findByText('New account')).toBeInTheDocument();
  });
});
