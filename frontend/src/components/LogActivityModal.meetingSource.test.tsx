/**
 * Log Activity — Talent Solutions meeting fields (AE ramp, 0113).
 *
 * The ramp scorecard counts meetings by WHERE they came from. Since
 * 2026-12-10 the SERVER sets the source for every Talent Solutions meeting
 * (from the account's MSA and whether we met the person before): the form
 * SHOWS it read-only with why, sends nothing for an Account Executive, and
 * only a Head of Operations / admin may Change (override) it. The fields exist
 * only for a Staffing viewer logging a MEETING; Services posts what it always did.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

let division: 'services' | 'staffing' = 'staffing';
vi.mock('@/lib/division', () => ({ useDivision: () => ({ division, isStaffing: division === 'staffing' }) }));
let role = 'account_manager';
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { role } }) }));
const toastError = vi.fn();
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: (m: string) => toastError(m) } }));

const create = vi.fn();
const suggest = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Activities: { create: (...a: unknown[]) => create(...a) },
  Staffing: { suggestMeetingSource: (...a: unknown[]) => suggest(...a) },
  Documents: { list: vi.fn().mockResolvedValue([]) },
}));

// The ONE Staffing lead form is reused, not rebuilt — stub it so the test sees
// exactly what the modal hands it.
vi.mock('@/components/staffing/StaffingForms', () => ({
  StaffingLeadDialog: (p: { open: boolean; defaultAccountId?: string; defaultHiringManagerId?: string; defaultDescription?: string }) =>
    p.open ? (
      <div data-testid="lead-form">
        {JSON.stringify({ a: p.defaultAccountId, hm: p.defaultHiringManagerId, d: p.defaultDescription })}
      </div>
    ) : null,
}));

import { LogActivityModal } from './LogActivityModal';

beforeEach(() => {
  division = 'staffing';
  role = 'account_manager';
  create.mockReset().mockResolvedValue({});
  suggest.mockReset().mockResolvedValue({ source: 'msa_check_in', label: 'Existing MSA: check-in', why: 'Acme has an active MSA and Dana has met us before.' });
  toastError.mockReset();
});

const open = (props: Record<string, unknown> = {}) =>
  render(<LogActivityModal open onClose={() => {}} accountId="acc-1" contactId="con-1" initialType="meeting" {...props} />);

const typeSubject = () =>
  fireEvent.change(screen.getByPlaceholderText(/Discovery call/), { target: { value: 'Quarterly check-in' } });

const submit = () => fireEvent.click(screen.getByRole('button', { name: /Log Activity/ }));

describe('LogActivityModal — Staffing meeting source', () => {
  it('shows the automatic source read-only, with why - nothing to pick', async () => {
    open();
    await waitFor(() => expect(screen.getByTestId('meeting-source-auto')).toHaveTextContent('Existing MSA: check-in'));
    expect(suggest).toHaveBeenCalledWith({ account_id: 'acc-1', contact_id: 'con-1', lead_id: undefined, requirement_id: undefined });
    expect(screen.getByTestId('meeting-source-why')).toHaveTextContent('Automatic: Acme has an active MSA');
    expect(screen.queryByRole('radiogroup')).toBeNull();
    expect(screen.queryByTestId('meeting-source-change')).toBeNull();
  });

  it('an Account Executive sends no source (the server sets it), but sends pain points and projects', async () => {
    open();
    await screen.findByText('Existing MSA: check-in');
    typeSubject();
    fireEvent.change(screen.getByLabelText(/Pain points/), { target: { value: ' slow hiring ' } });
    fireEvent.change(screen.getByLabelText(/Upcoming projects/), { target: { value: 'Cloud migration in Q2' } });
    submit();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    const body = create.mock.calls[0][0];
    expect(body).toMatchObject({
      activity_type: 'meeting', account_id: 'acc-1', contact_id: 'con-1',
      pain_points: 'slow hiring', upcoming_projects: 'Cloud migration in Q2',
    });
    expect(body).not.toHaveProperty('meeting_source');
  });

  it('a lookup that fails still lets the meeting be logged - the server sets the source', async () => {
    suggest.mockRejectedValue(new Error('down'));
    open();
    expect(await screen.findByText('Set automatically when saved')).toBeInTheDocument();
    typeSubject();
    submit();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(toastError).not.toHaveBeenCalled();
  });

  it('a Head of Operations may Change it, and only then is a source sent', async () => {
    role = 'staffing_head';
    open();
    await screen.findByText('Existing MSA: check-in');
    fireEvent.click(screen.getByTestId('meeting-source-change'));
    expect(screen.getByRole('radio', { name: 'Existing MSA: check-in' })).toHaveAttribute('aria-checked', 'true');
    fireEvent.click(screen.getByRole('radio', { name: 'Net-new lead list' }));
    expect(screen.getByTestId('meeting-source-override-note')).toHaveTextContent('recorded in the');
    typeSubject();
    submit();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create.mock.calls[0][0]).toMatchObject({ meeting_source: 'net_new_lead_list' });
  });

  it('"+ Create lead from this" opens the shared lead form prefilled, and logs nothing', async () => {
    open();
    fireEvent.change(screen.getByLabelText(/Upcoming projects/), { target: { value: 'Data platform rebuild' } });
    fireEvent.click(screen.getByRole('button', { name: /Create lead from this/ }));
    expect(screen.getByTestId('lead-form')).toHaveTextContent('"a":"acc-1"');
    expect(screen.getByTestId('lead-form')).toHaveTextContent('"hm":"con-1"');
    expect(screen.getByTestId('lead-form')).toHaveTextContent('"d":"Data platform rebuild"');
    expect(create).not.toHaveBeenCalled();
  });

  it('a call hides the meeting fields and sends none of them', async () => {
    open({ initialType: 'call' });
    expect(screen.queryByTestId('meeting-source')).toBeNull();
    expect(screen.queryByLabelText(/Pain points/)).toBeNull();
    typeSubject();
    submit();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    const body = create.mock.calls[0][0];
    expect(body).not.toHaveProperty('meeting_source');
    expect(body).not.toHaveProperty('pain_points');
    expect(body).not.toHaveProperty('upcoming_projects');
    expect(suggest).not.toHaveBeenCalled();
  });
});

describe('LogActivityModal — Services is unchanged', () => {
  it('a Services meeting renders no source/pain/upcoming fields and sends none', async () => {
    division = 'services';
    open();
    expect(screen.queryByTestId('meeting-source')).toBeNull();
    expect(screen.queryByLabelText(/Upcoming projects/)).toBeNull();
    expect(screen.queryByRole('button', { name: /Create lead from this/ })).toBeNull();
    typeSubject();
    submit();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    const body = create.mock.calls[0][0];
    expect(body).not.toHaveProperty('meeting_source');
    expect(body).not.toHaveProperty('pain_points');
    expect(body).not.toHaveProperty('upcoming_projects');
    expect(suggest).not.toHaveBeenCalled();
  });
});
