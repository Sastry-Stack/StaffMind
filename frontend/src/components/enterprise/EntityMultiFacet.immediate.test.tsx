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
