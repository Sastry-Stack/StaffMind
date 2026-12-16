/**
 * Close Won — "Working this role" on each role (2026-12-10).
 *
 * Each role of the new opportunity can be handed to its people as the lead is
 * closed won, with the SAME roster and multi-select the Team dialog uses. The
 * team is optional (a role can be handed to recruiting later) and travels as
 * that role's `assignee_ids` - never mixed up between roles.
 */
import { beforeAll, describe, it, expect, vi, beforeEach } from 'vitest';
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

const convertLead = vi.fn();
const team = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Staffing: {
    convertLead: (...a: unknown[]) => convertLead(...a),
    team: () => team(),
    moneyPreview: vi.fn().mockResolvedValue({ rows: [], total: {} }),
  },
  Accounts: { create: vi.fn(), update: vi.fn() },
  Contacts: { create: vi.fn(), update: vi.fn() },
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u0', role: 'staffing_head' } }) }));

import { ConvertLeadDialog } from './StaffingForms';

const LEAD = {
  id: 'l1', subject: 'Cloud team', staffing_type: 'tm_consulting', account_id: 'a1',
  hiring_manager_contact_id: 'hm1', est_bill_rate: 100, est_pay_rate: 80,
} as never;

const PEOPLE = [
  { id: 'r1', name: 'Priya Raman', role: 'recruiter' },
  { id: 'r2', name: 'David Lee', role: 'recruiter' },
];

beforeEach(() => {
  convertLead.mockReset().mockResolvedValue({ id: 'l1' });
  team.mockReset().mockResolvedValue(PEOPLE);
});

const pick = async (testid: string, name: string) => {
  fireEvent.click(await screen.findByTestId(testid));
  fireEvent.click(await screen.findByRole('option', { name: new RegExp(name) }));
  fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
};

describe('Close Won — Working this role', () => {
  it('offers a Working this role picker on each role, from the team roster', async () => {
    render(<ConvertLeadDialog open onClose={() => {}} lead={LEAD} onConverted={() => {}} />);
    expect(await screen.findByTestId('convert-team-row-0')).toHaveTextContent('Working this requirement');
    expect(team).toHaveBeenCalledTimes(1);
  });

  it('sends each role its own team, and an empty team when none is picked', async () => {
    render(<ConvertLeadDialog open onClose={() => {}} lead={LEAD} onConverted={() => {}} />);
    await pick('convert-team-0', 'Priya Raman');
    fireEvent.click(screen.getByRole('button', { name: /Add requirement/ }));
    await screen.findByTestId('convert-team-row-1');
    fireEvent.change(document.getElementById('convert-title-1') as HTMLInputElement,
      { target: { value: 'QA Engineer' } });
    fireEvent.click(screen.getByRole('button', { name: 'Close Won' }));
    await waitFor(() => expect(convertLead).toHaveBeenCalledTimes(1));
    const roles = convertLead.mock.calls[0][1];
    expect(roles[0].assignee_ids).toEqual(['r1']);
    expect(roles[1].assignee_ids).toEqual([]);
  });
});

describe('Close Won — actions on top (2026-12-10)', () => {
  it('puts Add role, Cancel and Close Won in a bar above the roles, and Add role focuses the new role', async () => {
    render(<ConvertLeadDialog open onClose={() => {}} lead={LEAD} onConverted={() => {}} />);
    const bar = await screen.findByTestId('convert-actions');
    const firstRow = screen.getByTestId('convert-row-0');
    // The bar comes BEFORE the roles in the page order.
    expect(bar.compareDocumentPosition(firstRow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    for (const name of [/Add requirement/, /^Cancel$/, /^Close Won$/]) {
      expect(bar.querySelector('button') && [...bar.querySelectorAll('button')].some((b) => name.test(b.textContent ?? ''))).toBe(true);
    }
    // Only one Add role / Close Won on the form - no second copy at the bottom.
    expect(screen.getAllByRole('button', { name: /Add requirement/ })).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: 'Close Won' })).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: /Add requirement/ }));
    await waitFor(() => expect(document.activeElement?.id).toBe('convert-title-1'));
    expect(screen.getByTestId('convert-summary')).toHaveTextContent('2 requirements');
  });
});
