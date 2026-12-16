/**
 * CloseDealDialog — the blocked-field contract.
 *
 * Governance means this dialog refuses to submit more often than most: a win
 * reason, an "Other" explanation, and — when finalizing a hard win (RD §C.2) —
 * a governed exception plus an evidence reference. A toast said WHAT was
 * missing but never WHERE, so these tests pin that the offending field is
 * marked invalid, names its own error, and takes focus.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

let role = 'sales_manager';
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { role } }) }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/lib/api/endpoints', () => ({
  Opportunities: { closeWon: vi.fn(), closeLost: vi.fn() },
}));
vi.mock('@/lib/api/adapters', () => ({ toOpportunity: (o: unknown) => o }));
// The attach-proof section has its own suite; stub it out so this one stays
// about validation.
vi.mock('@/components/shared/SupportingDocuments', () => ({
  SupportingDocuments: () => null,
}));

import { CloseDealDialog } from './CloseDealDialog';
import { Opportunities as OpportunitiesApi } from '@/lib/api/endpoints';
import { toast } from 'sonner';

const api = OpportunitiesApi as unknown as Record<string, ReturnType<typeof vi.fn>>;
const errorToast = (toast as unknown as { error: ReturnType<typeof vi.fn> }).error;

// `value` + `currency` are the PURSUIT ESTIMATE the dialog shows beside the
// closed-amount intake. They are read-only there — the dialog must never write
// them back — but the intake cannot state its fallback ("leave blank and this
// books the pursued amount") without them.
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
    openWon('finalize'); // finalize forced on — evidence is required
    fireEvent.change(screen.getByLabelText('How is this win evidenced? *'),
      { target: { value: 'customer_paper' } });
    fireEvent.click(screen.getByRole('button', { name: 'Finalize Win' }));

    const field = screen.getByLabelText('Evidence reference *');
    await waitFor(() => expect(field).toHaveAttribute('aria-invalid', 'true'));
    // Named at the field, not only in a toast that floats in a corner.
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
    // Win reasons became MULTI-select (2026-08-13), so this is a GROUP of
    // toggles rather than a <select> — the refusal marks the group.
    openWon('close');
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Win' }));

    // The contract is what the USER sees plus the refusal itself: the group is
    // ring-highlighted (a class, not an attribute — see useFieldGuard.badGroup),
    // the sentence names the fix, and nothing was submitted.
    const group = screen.getByRole('group', { name: 'Win reasons' });
    expect(group.className).toMatch(/ring-destructive/);
    expect(screen.getByRole('alert'))
      .toHaveTextContent('Pick at least one reason before confirming.');
    expect(api.closeWon).not.toHaveBeenCalled();
  });

  it('sends EVERY reason the user picked, not just the last one', async () => {
    // The whole point of the change: the old single select discarded the rest.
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
    fireEvent.click(pricing);                       // toggle it back off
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

/**
 * The closed-won amount intake (RD §H, migration 0071).
 *
 * `close_won` used to take no amount at all, so every won-revenue number in
 * the product reused the rep's PURSUIT ESTIMATE as the outcome. The fix is
 * only as good as this field: if it sends a wrong figure, or sends one when
 * the closer stated none, it corrupts the book more confidently than the bug
 * it replaces.
 *
 * The design decision these tests protect is that BLANK IS VALID and blank is
 * NOT a captured amount. The alternative — pre-filling the estimate — would
 * put the system's guess one click from being recorded as a stated outcome,
 * which is the assumption the intake exists to remove.
 */
describe('CloseDealDialog — the closed-won amount', () => {
  const amountField = () => screen.getByLabelText(/Final closed amount/i);

  it('starts empty and says what happens if it is left that way', () => {
    openWon();
    expect(amountField()).toHaveValue('');
    // The consequence is stated, not implied: without this sentence the closer
    // cannot tell that the book will carry an estimate rather than an outcome.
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
    // Absent, not null and not 0. The server reads absence as "not stated";
    // a 0 would book a real win at nothing, and a null would be rejected.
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
    // A STRING: a NUMERIC(14,2) figure must not pass through a JS float on the
    // way out, or a large amount comes back a few cents different.
    expect(body.won_amount).toBe('220000');
    // Omitted because it equals the deal's own currency — one fewer field on
    // the wire is one fewer way for the pair to disagree.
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
    // A deal pursued in USD can contract in EUR. Dropping this would file a
    // EUR figure under USD — an FX error in every downstream conversion.
    expect(body.won_currency).toBe('EUR');
  });

  it('accepts what a person actually types off a purchase order', async () => {
    api.closeWon.mockResolvedValue({ id: 'opp-1' });
    openWon();
    fireEvent.click(screen.getByRole('checkbox', { name: /Better Technical Fit/ }));
    // Commas and a currency symbol are how the figure is written on the paper
    // the closer is reading from. Refusing them would be pedantry about
    // formatting the user had no reason to think mattered.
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

    // NUMERIC(14,2) would silently round this, so the value stored would not
    // be the value typed — on a revenue figure that is not acceptable.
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
    // The refusal names the limit — "too large" without a number leaves the
    // user guessing how much to delete.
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
    // Finalizing is the moment revenue is BOOKED, so it is the moment the
    // amount matters most — an intake only on the provisional path would miss
    // exactly the closes that hit the book.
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
    // A lost deal books nothing. Rule 11: a field that only makes sense in one
    // branch must not render in the other.
    expect(screen.queryByLabelText(/Final closed amount/i)).toBeNull();
  });

  it('shows no currency picker until an amount is typed', () => {
    openWon();
    // A currency select beside an empty amount is a control with nothing to
    // act on, and the deal's own currency is the answer in nearly every case.
    expect(screen.queryByLabelText('Closed amount currency')).toBeNull();
    fireEvent.change(amountField(), { target: { value: '1' } });
    expect(screen.getByLabelText('Closed amount currency')).toBeInTheDocument();
  });
});
