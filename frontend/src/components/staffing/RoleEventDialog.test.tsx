/**
 * RoleEventDialog — a submittal or client interview on one role (0113).
 *
 * The refusals mirror the server's (required fields, candidates 1–100, only a
 * SCHEDULED interview may be in the future) and must land on the field, never
 * as a bare toast with the request already gone out.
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

const logRoleEvent = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Staffing: { logRoleEvent: (...a: unknown[]) => logRoleEvent(...a) },
}));

const toastError = vi.fn();
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: (m: string) => toastError(m) } }));

vi.mock('@/lib/format', () => ({ localTodayISO: () => '2026-12-07' }));

import { RoleEventDialog } from './RoleEventDialog';

const ROLE = { id: 'role-1', title: 'QA Engineer' } as never;

const open = (mode: 'submittal' | 'interview', onSaved = vi.fn()) => {
  render(
    <RoleEventDialog open mode={mode} requirementId="req-1" role={ROLE} onClose={() => {}} onSaved={onSaved} />,
  );
  return onSaved;
};

const field = (label: RegExp) => screen.getByLabelText(label) as HTMLInputElement;
const submit = (name: RegExp) => fireEvent.click(screen.getByRole('button', { name }));

beforeEach(() => {
  logRoleEvent.mockReset().mockResolvedValue({ id: 'req-1' });
  toastError.mockReset();
});

describe('RoleEventDialog — submittal', () => {
  it('defaults the date to today and refuses a missing candidate count on the field', async () => {
    open('submittal');
    expect(field(/Date/).value).toBe('2026-12-07');
    submit(/Log submittal/);
    await waitFor(() => expect(toastError).toHaveBeenCalled());
    expect(field(/Candidates/).getAttribute('aria-invalid')).toBe('true');
    expect(logRoleEvent).not.toHaveBeenCalled();
  });

  it('refuses a count outside 1–100', async () => {
    open('submittal');
    fireEvent.change(field(/Candidates/), { target: { value: '101' } });
    submit(/Log submittal/);
    await waitFor(() => expect(toastError).toHaveBeenCalledWith(expect.stringMatching(/between 1 and 100/)));
    expect(field(/Candidates/).getAttribute('aria-invalid')).toBe('true');
    expect(logRoleEvent).not.toHaveBeenCalled();
  });

  it('refuses a future date', async () => {
    open('submittal');
    fireEvent.change(field(/Date/), { target: { value: '2026-12-20' } });
    fireEvent.change(field(/Candidates/), { target: { value: '3' } });
    submit(/Log submittal/);
    await waitFor(() => expect(toastError).toHaveBeenCalled());
    expect(field(/Date/).getAttribute('aria-invalid')).toBe('true');
    expect(logRoleEvent).not.toHaveBeenCalled();
  });

  it('sends kind, date and count — and nothing interview-only', async () => {
    const onSaved = open('submittal');
    fireEvent.change(field(/Candidates/), { target: { value: '3' } });
    submit(/Log submittal/);
    await waitFor(() => expect(logRoleEvent).toHaveBeenCalled());
    expect(logRoleEvent).toHaveBeenCalledWith('req-1', 'role-1', {
      kind: 'submittal', occurred_on: '2026-12-07', candidates: 3,
    });
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith({ id: 'req-1' }));
  });

  it('routes a server refusal naming a field onto that field', async () => {
    logRoleEvent.mockRejectedValue({
      response: { data: { error: { code: 'VALIDATION', message: 'Not in the future.', details: { field: 'occurred_on' } } } },
    });
    open('submittal');
    fireEvent.change(field(/Candidates/), { target: { value: '2' } });
    submit(/Log submittal/);
    await waitFor(() => expect(toastError).toHaveBeenCalledWith('Not in the future.'));
    expect(field(/Date/).getAttribute('aria-invalid')).toBe('true');
  });
});

describe('RoleEventDialog — interview', () => {
  it('refuses a missing status before anything is sent', async () => {
    open('interview');
    fireEvent.change(field(/Candidates/), { target: { value: '2' } });
    submit(/Log interview/);
    await waitFor(() => expect(toastError).toHaveBeenCalled());
    expect(screen.getByTestId('role-event-status').getAttribute('aria-invalid')).toBe('true');
    expect(logRoleEvent).not.toHaveBeenCalled();
  });

  it('refuses a COMPLETED interview dated in the future', async () => {
    open('interview');
    fireEvent.click(screen.getByLabelText('Completed'));
    fireEvent.change(field(/Date/), { target: { value: '2026-12-20' } });
    fireEvent.change(field(/Candidates/), { target: { value: '2' } });
    submit(/Log interview/);
    await waitFor(() => expect(toastError).toHaveBeenCalledWith(expect.stringMatching(/Scheduled/)));
    expect(field(/Date/).getAttribute('aria-invalid')).toBe('true');
    expect(logRoleEvent).not.toHaveBeenCalled();
  });

  it('allows a SCHEDULED interview in the future and sends round and note', async () => {
    open('interview');
    fireEvent.click(screen.getByLabelText('Scheduled'));
    fireEvent.change(field(/Date/), { target: { value: '2026-12-20' } });
    fireEvent.change(field(/Candidates/), { target: { value: '2' } });
    fireEvent.change(field(/Round/), { target: { value: 'second' } });
    fireEvent.change(field(/Note/), { target: { value: 'Panel' } });
    submit(/Log interview/);
    await waitFor(() => expect(logRoleEvent).toHaveBeenCalled());
    expect(logRoleEvent).toHaveBeenCalledWith('req-1', 'role-1', {
      kind: 'interview_scheduled', occurred_on: '2026-12-20', candidates: 2,
      interview_round: 'second', note: 'Panel',
    });
    expect(toastError).not.toHaveBeenCalled();
  });

  it('sends a completed interview with no round as null', async () => {
    open('interview');
    fireEvent.click(screen.getByLabelText('Completed'));
    fireEvent.change(field(/Candidates/), { target: { value: '1' } });
    submit(/Log interview/);
    await waitFor(() => expect(logRoleEvent).toHaveBeenCalled());
    expect(logRoleEvent.mock.calls[0][2]).toEqual({
      kind: 'interview_completed', occurred_on: '2026-12-07', candidates: 1, interview_round: null, note: null,
    });
  });
});

describe('RoleEventDialog — a position’s status (0114)', () => {
  const POS = {
    id: 'pos-4', seq: 4, outcome: 'open', outcome_reason: null, decided_by_name: null, decided_at: null,
    progress: { kind: 'interview_completed', interview_round: 'first', label: 'First round interview completed', occurred_on: '2026-12-05' },
  } as never;
  const openPos = () => render(
    <RoleEventDialog open mode="position" requirementId="req-1" role={ROLE} position={POS}
      onClose={() => {}} onSaved={vi.fn()} />,
  );

  it('fills in the position and shows where it is now', () => {
    openPos();
    expect(screen.getByTestId('role-event-position')).toHaveValue('Position 4');
    expect(screen.getByTestId('role-event-position')).toHaveAttribute('readonly');
    expect(screen.getByText('Now: First round interview completed')).toBeInTheDocument();
  });

  it('refuses saving without a status, on the field', async () => {
    openPos();
    submit(/Save status/);
    await waitFor(() => expect(screen.getByTestId('role-event-step')).toHaveAttribute('aria-invalid', 'true'));
    expect(logRoleEvent).not.toHaveBeenCalled();
  });

  it('offers exactly Sourcing, Submitted, Interview, Offer - no rounds (2026-12-10)', () => {
    openPos();
    const opts = [...(screen.getByTestId('role-event-step') as HTMLSelectElement).options].map((o) => o.textContent);
    expect(opts.filter((o) => o && !/Choose|Select/i.test(o))).toEqual(['Sourcing', 'Submitted', 'Interview', 'Offer']);
  });

  it('Interview asks which one - scheduled or completed, first/second/third round (2026-12-10)', () => {
    openPos();
    expect(screen.queryByTestId('role-event-interview')).toBeNull();
    fireEvent.change(screen.getByTestId('role-event-step'), { target: { value: 'interview' } });
    const sel = screen.getByTestId('role-event-interview') as HTMLSelectElement;
    expect([...sel.querySelectorAll('optgroup')].map((g) => g.label)).toEqual(['Scheduled', 'Completed']);
    expect([...sel.options].map((o) => o.textContent).filter((o) => o !== 'Choose…')).toEqual([
      'First round scheduled', 'Second round scheduled', 'Third round scheduled',
      'First round completed', 'Second round completed', 'Third round completed',
    ]);
    // Only Interview has rounds.
    fireEvent.change(screen.getByTestId('role-event-step'), { target: { value: 'offer' } });
    expect(screen.queryByTestId('role-event-interview')).toBeNull();
  });

  it('refuses Interview without choosing which one, on that field', async () => {
    openPos();
    fireEvent.change(screen.getByTestId('role-event-step'), { target: { value: 'interview' } });
    submit(/Save status/);
    await waitFor(() => expect(screen.getByTestId('role-event-interview')).toHaveAttribute('aria-invalid', 'true'));
    expect(logRoleEvent).not.toHaveBeenCalled();
  });

  it('sends the chosen interview as kind + round, tied to the position', async () => {
    openPos();
    fireEvent.change(screen.getByTestId('role-event-step'), { target: { value: 'interview' } });
    fireEvent.change(screen.getByTestId('role-event-interview'), { target: { value: 'completed:second' } });
    submit(/Save status/);
    await waitFor(() => expect(logRoleEvent).toHaveBeenCalled());
    expect(logRoleEvent).toHaveBeenCalledWith('req-1', 'role-1', {
      kind: 'interview_completed', occurred_on: '2026-12-07', candidates: 1,
      interview_round: 'second', note: null, position_id: 'pos-4',
    });
  });

  it('lets a SCHEDULED interview be dated ahead, but not a completed one', async () => {
    openPos();
    fireEvent.change(screen.getByTestId('role-event-step'), { target: { value: 'interview' } });
    fireEvent.change(screen.getByTestId('role-event-interview'), { target: { value: 'completed:third' } });
    fireEvent.change(field(/Date/), { target: { value: '2026-12-20' } });
    submit(/Save status/);
    await waitFor(() => expect(field(/Date/)).toHaveAttribute('aria-invalid', 'true'));
    expect(logRoleEvent).not.toHaveBeenCalled();
    fireEvent.change(screen.getByTestId('role-event-interview'), { target: { value: 'scheduled:third' } });
    submit(/Save status/);
    await waitFor(() => expect(logRoleEvent).toHaveBeenCalled());
    expect(logRoleEvent.mock.calls[0][2]).toMatchObject({
      kind: 'interview_scheduled', interview_round: 'third', occurred_on: '2026-12-20',
    });
  });

  it('sends Sourcing and Offer as their own steps', async () => {
    openPos();
    fireEvent.change(screen.getByTestId('role-event-step'), { target: { value: 'offer' } });
    submit(/Save status/);
    await waitFor(() => expect(logRoleEvent).toHaveBeenCalled());
    expect(logRoleEvent.mock.calls[0][2]).toMatchObject({ kind: 'offer', position_id: 'pos-4' });
  });

  it('maps "Submitted" onto a submittal with no round', async () => {
    openPos();
    fireEvent.change(screen.getByTestId('role-event-step'), { target: { value: 'submitted' } });
    submit(/Save status/);
    await waitFor(() => expect(logRoleEvent).toHaveBeenCalled());
    expect(logRoleEvent.mock.calls[0][2]).toMatchObject({ kind: 'submittal', interview_round: null, position_id: 'pos-4' });
  });

  it('asks how many candidates only for Submitted', async () => {
    openPos();
    expect(screen.queryByLabelText(/Candidates/)).toBeNull();
    fireEvent.change(screen.getByTestId('role-event-step'), { target: { value: 'interview' } });
    expect(screen.queryByLabelText(/Candidates/)).toBeNull();
    fireEvent.change(screen.getByTestId('role-event-step'), { target: { value: 'submitted' } });
    fireEvent.change(screen.getByLabelText(/Candidates/), { target: { value: '3' } });
    submit(/Save status/);
    await waitFor(() => expect(logRoleEvent).toHaveBeenCalled());
    expect(logRoleEvent.mock.calls[0][2]).toMatchObject({ kind: 'submittal', candidates: 3 });
  });
});
