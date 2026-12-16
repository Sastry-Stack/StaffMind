/**
 * MultiSelectField — the one multi-value form control.
 *
 * The behaviours pinned here are the ones that separate a real multi-select
 * from a single-select wearing an array: the popover STAYS OPEN across picks,
 * and what is selected is named on the trigger rather than counted. Both were
 * the point of replacing the Promote-to-Opportunity chip row.
 */
import { beforeAll, describe, expect, it, vi } from 'vitest';
// fireEvent, not user-event: this repo does not depend on @testing-library/
// user-event, and a test is not a reason to add a dependency.
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { MultiSelectField } from './MultiSelectField';

// Radix overlays drive off Pointer Events, which jsdom does not implement.
beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  if (!('PointerEvent' in window)) {
    (window as unknown as { PointerEvent: unknown }).PointerEvent = MouseEvent;
  }
  // Radix Popover measures its trigger to size the content; jsdom ships no
  // ResizeObserver, so without this the popover throws on open.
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
  // Radix Popover opens on CLICK (its DropdownMenu sibling is the one that
  // opens on pointerdown) — the chip/clear affordances inside the trigger
  // stop propagation precisely so they don't reach this handler.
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
    // The single-select regression this control exists to avoid: EntityPicker
    // closes on select, which makes picking three offerings three round trips.
    const onChange = vi.fn();
    render(<MultiSelectField value={[]} onChange={onChange} options={OPTIONS} />);
    await openMenu();

    fireEvent.click(screen.getByText('CLD — Cloud'));

    expect(onChange).toHaveBeenCalledWith(['b']);
    // Still open — the list is right there for the next pick.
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

    // By role, not text: an already-selected label appears TWICE while the
    // menu is open — once as a chip on the trigger, once as its list row.
    fireEvent.click(screen.getByRole('option', { name: /ART — Application Rationalization/ }));

    expect(onChange).toHaveBeenCalledWith(['c']);
  });

  it('names each selection on the trigger instead of counting them', () => {
    render(<MultiSelectField value={['a', 'b']} onChange={() => {}} options={OPTIONS} />);
    // A bare "2 selected" would force the user to reopen to see WHAT is on.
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
    // An offering deactivated between load and pick must not leave a nameless
    // pill on the trigger.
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
    // THE TRIPWIRE for the `modal` prop on the Popover root.
    //
    // Without it, this control is unscrollable inside any dialog: Radix Dialog
    // wraps itself in react-remove-scroll, which blocks wheel and touch events
    // outside its own subtree, and PopoverContent portals to document.body —
    // outside it. The list renders a scrollbar that does not respond.
    //
    // jsdom cannot deliver a real wheel event through react-remove-scroll, so
    // this asserts the OBSERVABLE consequence of `modal` instead: a modal
    // Popover mounts its own scroll lock, which marks the body. Remove `modal`
    // from MultiSelectField and this fails.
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
