/**
 * DecideSeatDialog — close one seat Won (with placement dates) or Lost (with a
 * countable reason). The server refuses an end date on a Full-Time hire, so
 * the dialog must never render or send one.
 */
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  if (!('PointerEvent' in window)) {
    (window as unknown as { PointerEvent: unknown }).PointerEvent = MouseEvent;
  }
  if (!('ResizeObserver' in window)) {
    (window as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  }
});

const decidePosition = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Staffing: { decidePosition: (...a: unknown[]) => decidePosition(...a) },
}));

const toastError = vi.fn();
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: (m: string) => toastError(m) } }));

vi.mock('@/lib/format', () => ({ localTodayISO: () => '2026-12-07' }));

import { DecideSeatDialog, addMonthsISO } from './DecideSeatDialog';

const POS = { id: 'pos-1', seq: 2, outcome: 'open' } as never;
const role = (over: Record<string, unknown>) => ({
  id: 'role-1', title: 'QA Engineer', staffing_type: 'tm_consulting', start_date: '2027-01-04', duration_months: 6,
  has_rates: true, profit_per_week: 1000, hiring_fee: null, project_profit: null, ...over,
}) as never;

const open = (outcome: 'won' | 'lost', r: unknown) =>
  render(
    <DecideSeatDialog open outcome={outcome} requirementId="req-1" position={POS} role={r as never}
      onClose={() => {}} onSaved={() => {}} />,
  );

const field = (label: RegExp) => screen.getByLabelText(label) as HTMLInputElement;

beforeEach(() => {
  decidePosition.mockReset().mockResolvedValue({ id: 'req-1' });
  toastError.mockReset();
});

describe('addMonthsISO', () => {
  it('adds calendar months and clamps to the end of a short month', () => {
    expect(addMonthsISO('2027-01-04', 6)).toBe('2027-07-04');
    expect(addMonthsISO('2027-01-31', 1)).toBe('2027-02-28');
    expect(addMonthsISO('2026-11-15', 3)).toBe('2027-02-15');
  });
});

describe('DecideSeatDialog — won', () => {
  it('prefills start from the role and end from its duration, and sends both', async () => {
    open('won', role({}));
    expect(field(/Start date/).value).toBe('2027-01-04');
    expect(field(/End date/).value).toBe('2027-07-04');
    expect(screen.getByTestId('decide-win-adds').textContent).toMatch(/per week/);
    fireEvent.click(screen.getByRole('button', { name: 'Mark won' }));
    await waitFor(() => expect(decidePosition).toHaveBeenCalled());
    expect(decidePosition).toHaveBeenCalledWith('req-1', 'pos-1', 'won', undefined, {
      start_date: '2027-01-04', end_date: '2027-07-04',
    });
  });

  it('falls back to today with no role start, and leaves end blank with no duration', () => {
    open('won', role({ start_date: null, duration_months: null }));
    expect(field(/Start date/).value).toBe('2026-12-07');
    expect(field(/End date/).value).toBe('');
  });

  it('refuses an end before the start on the end field', async () => {
    open('won', role({}));
    fireEvent.change(field(/End date/), { target: { value: '2026-12-01' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mark won' }));
    await waitFor(() => expect(toastError).toHaveBeenCalled());
    expect(field(/End date/).getAttribute('aria-invalid')).toBe('true');
    expect(decidePosition).not.toHaveBeenCalled();
  });

  it('Full-Time: no end field, says permanent, and sends no end date', async () => {
    open('won', role({ staffing_type: 'full_time', profit_per_week: null, hiring_fee: 25000 }));
    expect(screen.queryByLabelText(/End date/)).toBeNull();
    expect(screen.getAllByText(/permanent/i).length).toBeGreaterThan(0);
    expect(screen.getByTestId('decide-win-adds').textContent).toMatch(/hiring fee/);
    fireEvent.click(screen.getByRole('button', { name: 'Mark won' }));
    await waitFor(() => expect(decidePosition).toHaveBeenCalled());
    const extra = decidePosition.mock.calls[0][4];
    expect(extra).toEqual({ start_date: '2027-01-04' });
    expect('end_date' in extra).toBe(false);
  });

  it('refuses a missing start date', async () => {
    open('won', role({}));
    fireEvent.change(field(/Start date/), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mark won' }));
    await waitFor(() => expect(toastError).toHaveBeenCalled());
    expect(field(/Start date/).getAttribute('aria-invalid')).toBe('true');
    expect(decidePosition).not.toHaveBeenCalled();
  });
});

describe('DecideSeatDialog — lost', () => {
  it('requires a reason, highlighted on the field', async () => {
    open('lost', role({}));
    fireEvent.click(screen.getByRole('button', { name: 'Mark lost' }));
    await waitFor(() => expect(toastError).toHaveBeenCalled());
    expect(field(/Reason/).getAttribute('aria-invalid')).toBe('true');
    expect(decidePosition).not.toHaveBeenCalled();
  });

  it('sends the loss reason and the note, and no dates', async () => {
    open('lost', role({}));
    fireEvent.change(field(/Reason/), { target: { value: 'competitor' } });
    fireEvent.change(field(/Note/), { target: { value: 'Lower bid' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mark lost' }));
    await waitFor(() => expect(decidePosition).toHaveBeenCalled());
    expect(decidePosition).toHaveBeenCalledWith('req-1', 'pos-1', 'lost', 'Lower bid', { loss_reason: 'competitor' });
  });

  it('routes a server refusal on loss_reason onto the reason field', async () => {
    decidePosition.mockRejectedValue({
      response: { data: { error: { code: 'VALIDATION', message: 'Pick a reason.', details: { field: 'loss_reason' } } } },
    });
    open('lost', role({}));
    fireEvent.change(field(/Reason/), { target: { value: 'rate' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mark lost' }));
    await waitFor(() => expect(toastError).toHaveBeenCalledWith('Pick a reason.'));
    expect(field(/Reason/).getAttribute('aria-invalid')).toBe('true');
  });
});
