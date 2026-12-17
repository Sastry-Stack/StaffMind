import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

let role = 'sales_manager';
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { role } }) }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/lib/api/endpoints', () => ({
  Opportunities: { closeWon: vi.fn(), closeLost: vi.fn() },
}));
vi.mock('@/lib/api/adapters', () => ({ toOpportunity: (o: unknown) => o }));
vi.mock('@/components/shared/SupportingDocuments', () => ({
  SupportingDocuments: () => null,
}));

import { CloseDealDialog } from './CloseDealDialog';
import { Opportunities as OpportunitiesApi } from '@/lib/api/endpoints';
import { toast } from 'sonner';

const api = OpportunitiesApi as unknown as Record<string, ReturnType<typeof vi.fn>>;
const errorToast = (toast as unknown as { error: ReturnType<typeof vi.fn> }).error;

const OPP = {
  id: 'opp-1',
  name: 'TechCorp Legacy Replatform',
  value: 250000,
  currency: 'USD' as const,
};

const openWon = (intent: 'close' | 'finalize' = 'close') =>
  render(
    <CloseDealDialog
      open
      outcome="won"
      opportunity={OPP}
      intent={intent}
      onClose={() => {}}
      onClosed={() => {}}
    />,
  );

beforeEach(() => {
  role = 'sales_manager';
  Object.values(api).forEach((f) => f.mockReset());
  errorToast.mockReset();
});

describe('CloseDealDialog — blocked fields', () => {
  it('highlights the evidence reference when finalizing without one', async () => {
    openWon('finalize');
    fireEvent.change(screen.getByLabelText('How is this win evidenced? *'),
      { target: { value: 'customer_paper' } });
    fireEvent.click(screen.getByRole('button', { name: 'Finalize Win' }));

    const field = screen.getByLabelText('Evidence reference *');
    await waitFor(() => expect(field).toHaveAttribute('aria-invalid', 'true'));
    expect(screen.getByRole('alert')).toHaveTextContent(/evidence reference/i);
    expect(errorToast).toHaveBeenCalledWith(
      'Add an evidence reference (a PO#, order-form link, or id).');
    expect(field).toHaveFocus();
    expect(api.closeWon).not.toHaveBeenCalled();
  });

  it('highlights the exception select before the evidence field', async () => {
    openWon('finalize');
    fireEvent.click(screen.getByRole('button', { name: 'Finalize Win' }));

    expect(screen.getByLabelText('How is this win evidenced? *'))
      .toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByLabelText('Evidence reference *'))
      .toHaveAttribute('aria-invalid', 'false');
  });

  it('clears the highlight as soon as the field is filled in', async () => {
    openWon('finalize');
    fireEvent.change(screen.getByLabelText('How is this win evidenced? *'),
      { target: { value: 'customer_paper' } });
    fireEvent.click(screen.getByRole('button', { name: 'Finalize Win' }));

    const field = screen.getByLabelText('Evidence reference *');
    await waitFor(() => expect(field).toHaveAttribute('aria-invalid', 'true'));
    fireEvent.change(field, { target: { value: 'PO-4471' } });
    expect(field).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('refuses a plain close with no win reason, and says how many are needed', async () => {
    openWon('close');
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    const group = screen.getByRole('group', { name: 'Win reasons' });
    expect(group.className).toMatch(/ring-destructive/);
    expect(screen.getByRole('alert'))
      .toHaveTextContent('Pick at least one reason before confirming.');
    expect(api.closeWon).not.toHaveBeenCalled();
  });

  it('sends EVERY reason the user picked, not just the last one', async () => {
    api.closeWon.mockResolvedValue({ id: 'opp-1' });
    openWon('close');
    fireEvent.click(screen.getByRole('checkbox', { name: /Competitive Pricing/ }));
    fireEvent.click(screen.getByRole('checkbox', { name: /Speed of Delivery/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    await waitFor(() => expect(api.closeWon).toHaveBeenCalled());
    const body = api.closeWon.mock.calls[0][1] as { reasons: string[] };
    expect(body.reasons).toEqual(['Competitive Pricing', 'Speed of Delivery']);
  });

  it('de-selecting a reason removes it', async () => {
    api.closeWon.mockResolvedValue({ id: 'opp-1' });
    openWon('close');
    const pricing = screen.getByRole('checkbox', { name: /Competitive Pricing/ });
    fireEvent.click(pricing);
    fireEvent.click(screen.getByRole('checkbox', { name: /Strong Relationship/ }));
    fireEvent.click(pricing);
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    await waitFor(() => expect(api.closeWon).toHaveBeenCalled());
    const body = api.closeWon.mock.calls[0][1] as { reasons: string[] };
    expect(body.reasons).toEqual(['Strong Relationship']);
  });

  it('"Other" is replaced by what the user typed, never the word "Other"', async () => {
    api.closeWon.mockResolvedValue({ id: 'opp-1' });
    openWon('close');
    fireEvent.click(screen.getByRole('checkbox', { name: /Other/ }));
    fireEvent.change(screen.getByLabelText('Describe the reason'),
      { target: { value: 'Incumbent lost their champion' } });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    await waitFor(() => expect(api.closeWon).toHaveBeenCalled());
    const body = api.closeWon.mock.calls[0][1] as { reasons: string[] };
    expect(body.reasons).toEqual(['Incumbent lost their champion']);
    expect(body.reasons).not.toContain('Other');
  });

  it('submits once the required fields are there', async () => {
    api.closeWon.mockResolvedValue({ id: 'opp-1' });
    openWon('finalize');
    fireEvent.change(screen.getByLabelText('How is this win evidenced? *'),
      { target: { value: 'customer_paper' } });
    fireEvent.change(screen.getByLabelText('Evidence reference *'),
      { target: { value: 'PO-4471' } });
    fireEvent.click(screen.getByRole('button', { name: 'Finalize Win' }));

    await waitFor(() => expect(api.closeWon).toHaveBeenCalledOnce());
    expect(api.closeWon.mock.calls[0][1]).toMatchObject({
      provisional: false, won_exception_reason: 'customer_paper', evidence_ref: 'PO-4471',
    });
    expect(errorToast).not.toHaveBeenCalled();
  });
});

describe('CloseDealDialog — the closed-won amount', () => {
  const amountField = () => screen.getByLabelText(/Final closed amount/i);

  it('starts empty and says what happens if it is left that way', () => {
    openWon();
    expect(amountField()).toHaveValue('');
    expect(
      screen.getByText(/Leave blank and this books the pursued amount/i),
    ).toBeInTheDocument();
  });

  it('submits with NO amount key when left blank', async () => {
    api.closeWon.mockResolvedValue({ id: 'opp-1' });
    openWon();
    fireEvent.click(screen.getByRole('checkbox', { name: /Better Technical Fit/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    await waitFor(() => expect(api.closeWon).toHaveBeenCalledOnce());
    const body = api.closeWon.mock.calls[0][1] as Record<string, unknown>;
    expect(body).not.toHaveProperty('won_amount');
    expect(body).not.toHaveProperty('won_currency');
  });

  it('sends the stated amount as a string, and no currency when it matches the deal', async () => {
    api.closeWon.mockResolvedValue({ id: 'opp-1' });
    openWon();
    fireEvent.click(screen.getByRole('checkbox', { name: /Better Technical Fit/ }));
    fireEvent.change(amountField(), { target: { value: '220000' } });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    await waitFor(() => expect(api.closeWon).toHaveBeenCalledOnce());
    const body = api.closeWon.mock.calls[0][1] as Record<string, unknown>;
    expect(body.won_amount).toBe('220000');
    expect(body).not.toHaveProperty('won_currency');
  });

  it('sends the currency when the deal contracted in a different one', async () => {
    api.closeWon.mockResolvedValue({ id: 'opp-1' });
    openWon();
    fireEvent.click(screen.getByRole('checkbox', { name: /Better Technical Fit/ }));
    fireEvent.change(amountField(), { target: { value: '200000' } });
    fireEvent.change(screen.getByLabelText('Closed amount currency'),
      { target: { value: 'EUR' } });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    await waitFor(() => expect(api.closeWon).toHaveBeenCalledOnce());
    const body = api.closeWon.mock.calls[0][1] as Record<string, unknown>;
    expect(body.won_amount).toBe('200000');
    expect(body.won_currency).toBe('EUR');
  });

  it('accepts what a person actually types off a purchase order', async () => {
    api.closeWon.mockResolvedValue({ id: 'opp-1' });
    openWon();
    fireEvent.click(screen.getByRole('checkbox', { name: /Better Technical Fit/ }));
    fireEvent.change(amountField(), { target: { value: '$1,250,000.50' } });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    await waitFor(() => expect(api.closeWon).toHaveBeenCalledOnce());
    expect((api.closeWon.mock.calls[0][1] as Record<string, unknown>).won_amount)
      .toBe('1250000.50');
  });

  it('refuses a non-numeric amount AT the field', async () => {
    openWon();
    fireEvent.click(screen.getByRole('checkbox', { name: /Better Technical Fit/ }));
    fireEvent.change(amountField(), { target: { value: 'about 220k' } });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    await waitFor(() =>
      expect(amountField()).toHaveAttribute('aria-invalid', 'true'));
    expect(errorToast).toHaveBeenCalledWith(
      'Enter the closed amount as a number, or leave it blank.');
    expect(amountField()).toHaveFocus();
    expect(api.closeWon).not.toHaveBeenCalled();
  });

  it('refuses a negative amount', async () => {
    openWon();
    fireEvent.click(screen.getByRole('checkbox', { name: /Better Technical Fit/ }));
    fireEvent.change(amountField(), { target: { value: '-5000' } });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    await waitFor(() =>
      expect(errorToast).toHaveBeenCalledWith('A closed amount cannot be negative.'));
    expect(api.closeWon).not.toHaveBeenCalled();
  });

  it('refuses a third decimal place rather than letting Postgres round it', async () => {
    openWon();
    fireEvent.click(screen.getByRole('checkbox', { name: /Better Technical Fit/ }));
    fireEvent.change(amountField(), { target: { value: '220000.123' } });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    await waitFor(() =>
      expect(errorToast).toHaveBeenCalledWith('Use at most two decimal places.'));
    expect(api.closeWon).not.toHaveBeenCalled();
  });

  it('names the ceiling when the amount is too large for the column', async () => {
    openWon();
    fireEvent.click(screen.getByRole('checkbox', { name: /Better Technical Fit/ }));
    fireEvent.change(amountField(), { target: { value: '9999999999999' } });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    await waitFor(() => expect(errorToast).toHaveBeenCalled());
    expect(String(errorToast.mock.calls[0][0])).toMatch(/999,999,999,999/);
    expect(api.closeWon).not.toHaveBeenCalled();
  });

  it('is offered on a finalized win too, not only a provisional one', async () => {
    api.closeWon.mockResolvedValue({ id: 'opp-1' });
    openWon('finalize');
    fireEvent.change(screen.getByLabelText('How is this win evidenced? *'),
      { target: { value: 'customer_paper' } });
    fireEvent.change(screen.getByLabelText('Evidence reference *'),
      { target: { value: 'PO-4471' } });
    fireEvent.change(amountField(), { target: { value: '221500.50' } });
    fireEvent.click(screen.getByRole('button', { name: 'Finalize Win' }));

    await waitFor(() => expect(api.closeWon).toHaveBeenCalledOnce());
    expect(api.closeWon.mock.calls[0][1]).toMatchObject({
      provisional: false, won_amount: '221500.50',
    });
  });

  it('is not offered on a loss', () => {
    render(
      <CloseDealDialog
        open
        outcome="lost"
        opportunity={OPP}
        onClose={() => {}}
        onClosed={() => {}}
      />,
    );
    expect(screen.queryByLabelText(/Final closed amount/i)).toBeNull();
  });

  it('shows no currency picker until an amount is typed', () => {
    openWon();
    expect(screen.queryByLabelText('Closed amount currency')).toBeNull();
    fireEvent.change(amountField(), { target: { value: '1' } });
    expect(screen.getByLabelText('Closed amount currency')).toBeInTheDocument();
  });
});
