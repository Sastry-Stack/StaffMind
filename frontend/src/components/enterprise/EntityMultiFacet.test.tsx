/**
 * EntityMultiFacet — the Account filter, searchable and multi-select.
 *
 * Every enumerable column (status, stage, owner, region) has been a checklist
 * for a long time. Account could not be: an org holds thousands, so the list
 * has to be searched rather than scrolled, and it shipped as a free-text
 * "contains" box that could only ever hold one answer. Worse, text widens
 * silently — "Ridge" matches Ridgeline AND Ridgeway — so it could not express
 * "these two companies" even approximately.
 *
 * Two behaviours carry the whole thing, and a reasonable implementation gets
 * both wrong:
 *
 *   * a TICKED row stays visible while you search for the next one. Search is
 *     a lens over the options, never over the selection;
 *   * ticks are BUFFERED and applied once, so choosing three accounts costs
 *     one refetch instead of three.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

import { EntityMultiFacet } from './EntityMultiFacet';

const ACCOUNTS = [
  { value: 'a1', label: 'Ridgeline Manufacturing' },
  { value: 'a2', label: 'Brightwater Logistics' },
  { value: 'a3', label: 'Meridian Health Systems' },
];

const search = vi.fn((q: string) =>
  Promise.resolve(
    q ? ACCOUNTS.filter((a) => a.label.toLowerCase().includes(q.toLowerCase())) : ACCOUNTS,
  ),
);

const mount = (value = '', onChange = vi.fn()) => {
  render(<EntityMultiFacet value={value} onChange={onChange} search={search} />);
  return onChange;
};

beforeEach(() => { search.mockClear(); });

describe('EntityMultiFacet', () => {
  it('lists what the search returns', async () => {
    mount();
    expect(await screen.findByText('Ridgeline Manufacturing')).toBeInTheDocument();
    expect(screen.getByText('Brightwater Logistics')).toBeInTheDocument();
  }, 30_000);

  it('ticks several and applies them ONCE, as a comma-list', async () => {
    const onChange = mount();
    fireEvent.click(await screen.findByText('Ridgeline Manufacturing'));
    fireEvent.click(screen.getByText('Brightwater Logistics'));

    // Nothing applied yet — the ticks are buffered.
    expect(onChange).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: /Apply/i }));
    expect(onChange).toHaveBeenCalledWith('a1,a2');
  }, 30_000);

  it('keeps a ticked account visible while you search for another', async () => {
    // THE property. Without it the only way to see what you had chosen is to
    // clear the search and hope.
    mount();
    fireEvent.click(await screen.findByText('Ridgeline Manufacturing'));

    fireEvent.change(screen.getByLabelText(/Search/i), { target: { value: 'bright' } });
    await waitFor(() => expect(screen.getByText('Brightwater Logistics')).toBeInTheDocument());

    expect(screen.getByText('Ridgeline Manufacturing')).toBeInTheDocument();
  }, 30_000);

  it('unticks a selected row', async () => {
    const onChange = mount('a1');
    fireEvent.click(await screen.findByText('Ridgeline Manufacturing'));
    fireEvent.click(screen.getByRole('button', { name: /Apply/i }));
    expect(onChange).toHaveBeenCalledWith('');
  }, 30_000);

  it('clears immediately, without needing Apply', async () => {
    // Clear is an action, not a draft edit — "show me everything again" should
    // not need a second click to take effect.
    const onChange = mount('a1,a2');
    fireEvent.click(await screen.findByRole('button', { name: /Clear/i }));
    expect(onChange).toHaveBeenCalledWith('');
  }, 30_000);

  it('counts the selection on the Apply button', async () => {
    mount('a1,a2');
    expect(await screen.findByRole('button', { name: /Apply \(2\)/i })).toBeInTheDocument();
  }, 30_000);
});
