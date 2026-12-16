/**
 * EntityMultiFacet in `immediate` mode — the inline-in-a-dialog variant.
 *
 * The buffered default is right for a funnel popover: ticks accumulate, Apply
 * commits once, and the table refetches once instead of three times. Dropped
 * into a DIALOG it is wrong in a way that looks like nothing at all. The list
 * is permanently on screen, so Apply changes no pixel — it reads as a dead
 * button — while being the only thing that moves a tick from the buffer into
 * the value the dialog will submit. Tick a person, press Share, and the
 * dialog answers "choose at least one person" with that person ticked in
 * front of you.
 *
 * So the mode is pinned from both ends: immediate commits on the tick and
 * offers no Apply, and the default STAYS buffered — four grid popovers rely
 * on it, and a well-meant "just make it live" would cost them a refetch per
 * click (rule 12: one component, two honest modes, not two components).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

import { EntityMultiFacet } from './EntityMultiFacet';

const PEOPLE = [
  { value: 'u1', label: 'Dev SalesRep' },
  { value: 'u2', label: 'Dev PreSales' },
];

const search = vi.fn(() => Promise.resolve(PEOPLE));

beforeEach(() => { search.mockClear(); });

describe('EntityMultiFacet — immediate mode', () => {
  it('commits on the tick, with no Apply to press', async () => {
    const onChange = vi.fn();
    render(<EntityMultiFacet value="" onChange={onChange} search={search} immediate />);

    fireEvent.click(await screen.findByText('Dev SalesRep'));

    // The tick IS the commit. This is the bug the mode exists to kill: the
    // parent now holds the id without anybody pressing anything.
    expect(onChange).toHaveBeenCalledWith('u1');
    expect(screen.queryByRole('button', { name: /^Apply/i })).toBeNull();
  }, 30_000);

  it('accumulates across ticks rather than replacing', async () => {
    const onChange = vi.fn();
    const { rerender } = render(
      <EntityMultiFacet value="" onChange={onChange} search={search} immediate />,
    );
    fireEvent.click(await screen.findByText('Dev SalesRep'));
    expect(onChange).toHaveBeenLastCalledWith('u1');

    // The parent echoes the committed value back down, as a real one does.
    rerender(<EntityMultiFacet value="u1" onChange={onChange} search={search} immediate />);
    fireEvent.click(screen.getByText('Dev PreSales'));
    expect(onChange).toHaveBeenLastCalledWith('u1,u2');
  }, 30_000);

  it('unticks back off the committed value', async () => {
    const onChange = vi.fn();
    render(<EntityMultiFacet value="u1,u2" onChange={onChange} search={search} immediate />);
    fireEvent.click(await screen.findByText('Dev SalesRep'));
    expect(onChange).toHaveBeenLastCalledWith('u2');
  }, 30_000);

  it('shows Clear only once there is something to clear', async () => {
    const onChange = vi.fn();
    const { rerender } = render(
      <EntityMultiFacet value="" onChange={onChange} search={search} immediate />,
    );
    await screen.findByText('Dev SalesRep');
    expect(screen.queryByRole('button', { name: /Clear/i })).toBeNull();

    rerender(<EntityMultiFacet value="u1" onChange={onChange} search={search} immediate />);
    fireEvent.click(screen.getByRole('button', { name: /Clear/i }));
    expect(onChange).toHaveBeenLastCalledWith('');
  }, 30_000);

  it('leaves the DEFAULT buffered — the grid popovers still batch', async () => {
    const onChange = vi.fn();
    render(<EntityMultiFacet value="" onChange={onChange} search={search} />);

    fireEvent.click(await screen.findByText('Dev SalesRep'));
    fireEvent.click(screen.getByText('Dev PreSales'));
    expect(onChange).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: /Apply/i }));
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenCalledWith('u1,u2');
  }, 30_000);
});
