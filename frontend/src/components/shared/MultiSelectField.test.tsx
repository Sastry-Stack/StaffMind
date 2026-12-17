import { beforeAll, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { MultiSelectField } from './MultiSelectField';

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

const OPTIONS = [
  { id: 'a', label: 'ART — Application Rationalization' },
  { id: 'b', label: 'CLD — Cloud' },
  { id: 'c', label: 'DATA — Data Platform' },
];

const openMenu = async () => {
  fireEvent.click(screen.getByRole('combobox'));
  await waitFor(() => expect(screen.getByPlaceholderText('Type to search…')).toBeInTheDocument());
};

describe('MultiSelectField', () => {
  it('shows the placeholder when nothing is selected', () => {
    render(
      <MultiSelectField value={[]} onChange={() => {}} options={OPTIONS}
        placeholder="Select additional offerings…" />,
    );
    expect(screen.getByText('Select additional offerings…')).toBeInTheDocument();
  });

  it('stays open after a pick, so several can be chosen in one visit', async () => {
    const onChange = vi.fn();
    render(<MultiSelectField value={[]} onChange={onChange} options={OPTIONS} />);
    await openMenu();

    fireEvent.click(screen.getByText('CLD — Cloud'));

    expect(onChange).toHaveBeenCalledWith(['b']);
    expect(screen.getByPlaceholderText('Type to search…')).toBeInTheDocument();
  });

  it('adds to the selection rather than replacing it', async () => {
    const onChange = vi.fn();
    render(<MultiSelectField value={['a']} onChange={onChange} options={OPTIONS} />);
    await openMenu();

    fireEvent.click(screen.getByText('DATA — Data Platform'));

    expect(onChange).toHaveBeenCalledWith(['a', 'c']);
  });

  it('deselects an already-selected option', async () => {
    const onChange = vi.fn();
    render(<MultiSelectField value={['a', 'c']} onChange={onChange} options={OPTIONS} />);
    await openMenu();

    fireEvent.click(screen.getByRole('option', { name: /ART — Application Rationalization/ }));

    expect(onChange).toHaveBeenCalledWith(['c']);
  });

  it('names each selection on the trigger instead of counting them', () => {
    render(<MultiSelectField value={['a', 'b']} onChange={() => {}} options={OPTIONS} />);
    expect(screen.getByText('ART — Application Rationalization')).toBeInTheDocument();
    expect(screen.getByText('CLD — Cloud')).toBeInTheDocument();
  });

  it('collapses past maxChips so the trigger cannot grow unbounded', () => {
    render(
      <MultiSelectField value={['a', 'b', 'c']} onChange={() => {}} options={OPTIONS}
        maxChips={2} />,
    );
    expect(screen.getByText('+1 more')).toBeInTheDocument();
  });

  it('removes one value from its chip without opening the menu', () => {
    const onChange = vi.fn();
    render(<MultiSelectField value={['a', 'b']} onChange={onChange} options={OPTIONS} />);

    fireEvent.click(screen.getByRole('button', { name: 'Remove CLD — Cloud' }));

    expect(onChange).toHaveBeenCalledWith(['a']);
    expect(screen.queryByPlaceholderText('Type to search…')).not.toBeInTheDocument();
  });

  it('clears everything at once', () => {
    const onChange = vi.fn();
    render(<MultiSelectField value={['a', 'b']} onChange={onChange} options={OPTIONS} />);

    fireEvent.click(screen.getByRole('button', { name: 'Clear all' }));

    expect(onChange).toHaveBeenCalledWith([]);
  });

  it('ignores ids with no matching option instead of rendering a blank chip', () => {
    render(<MultiSelectField value={['a', 'gone']} onChange={() => {}} options={OPTIONS} />);
    expect(screen.getByText('ART — Application Rationalization')).toBeInTheDocument();
    expect(screen.queryByText('+1 more')).not.toBeInTheDocument();
  });

  it('reports a load failure rather than showing an empty list', async () => {
    render(
      <MultiSelectField value={[]} onChange={() => {}} options={[]}
        error="Failed to load offerings" />,
    );
    await openMenu();
    expect(screen.getByText('Failed to load offerings')).toBeInTheDocument();
  });

  it('says so when there is genuinely nothing to choose', async () => {
    render(
      <MultiSelectField value={[]} onChange={() => {}} options={[]}
        emptyMessage="No other offerings configured." />,
    );
    await openMenu();
    await waitFor(() =>
      expect(screen.getByText('No other offerings configured.')).toBeInTheDocument());
  });

  it('locks body scroll when open, so a long list is scrollable inside a dialog', async () => {
    render(<MultiSelectField value={[]} onChange={() => {}} options={OPTIONS} />);
    expect(document.body).not.toHaveAttribute('data-scroll-locked');
    await openMenu();
    await waitFor(() =>
      expect(document.body).toHaveAttribute('data-scroll-locked'));
  });

  it('hides the remove affordances when disabled', () => {
    render(<MultiSelectField value={['a']} onChange={() => {}} options={OPTIONS} disabled />);
    expect(screen.queryByRole('button', { name: /^Remove / })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Clear all' })).not.toBeInTheDocument();
  });
});
