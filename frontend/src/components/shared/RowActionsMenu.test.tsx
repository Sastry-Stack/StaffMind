/**
 * RowActionsMenu — the row-lifecycle menu every listing grid shares.
 *
 * These pin the "honest absence" behaviour added after an org_admin reported
 * they could not delete leads or opportunities at all. The capability existed;
 * what was missing was any way to SEE it — the trigger sat at the far right
 * under a blank header, and on the converted/disqualified rows that dominate the
 * top of the list the action was omitted with no explanation.
 */
import { beforeAll, describe, expect, it, vi } from 'vitest';
// fireEvent, not user-event: this repo does not depend on @testing-library/
// user-event, and a test is not a reason to add a dependency.
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { RowActionsMenu, type RowAction } from './RowActionsMenu';

// Radix overlays drive off Pointer Events, which jsdom does not implement — the
// same four shims ExportMenu.test.tsx needs to open a shadcn menu.
beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  if (!('PointerEvent' in window)) {
    (window as unknown as { PointerEvent: unknown }).PointerEvent = MouseEvent;
  }
});

const open = async () => {
  // Radix opens on pointerdown, which fireEvent.click does not imply.
  fireEvent.pointerDown(
    screen.getByRole('button', { name: 'Row actions' }),
    { pointerType: 'mouse', button: 0, ctrlKey: false },
  );
  await waitFor(() => expect(screen.getByText('Open')).toBeInTheDocument());
};

const baseAction: RowAction = { key: 'open', label: 'Open', run: () => {} };

describe('RowActionsMenu', () => {
  it('renders nothing when there are no actions', () => {
    const { container } = render(<RowActionsMenu actions={[]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('runs an enabled action when chosen', async () => {
    const run = vi.fn();
    render(<RowActionsMenu actions={[baseAction, { key: 'edit', label: 'Edit details', run }]} />);
    await open();
    fireEvent.click(screen.getByText('Edit details'));
    expect(run).toHaveBeenCalledOnce();
  });

  it('shows a disabled action WITH its reason instead of hiding it', async () => {
    render(
      <RowActionsMenu
        actions={[
          baseAction,
          {
            key: 'delete',
            label: 'Delete',
            disabled: true,
            disabledReason: 'Converted — this lead now lives on as its opportunity.',
            run: () => {},
          },
        ]}
      />,
    );
    await open();
    // The label is present — an admin can see the capability exists...
    expect(screen.getByText('Delete')).toBeInTheDocument();
    // ...and why it does not apply to THIS row.
    expect(
      screen.getByText('Converted — this lead now lives on as its opportunity.'),
    ).toBeInTheDocument();
  });

  it('does not run a disabled action when clicked', async () => {
    const run = vi.fn();
    render(
      <RowActionsMenu
        actions={[baseAction, { key: 'delete', label: 'Delete', disabled: true, disabledReason: 'nope', run }]}
      />,
    );
    await open();
    fireEvent.click(screen.getByText('Delete'));
    expect(run).not.toHaveBeenCalled();
  });

  it('marks a disabled action aria-disabled so it is not announced as actionable', async () => {
    render(
      <RowActionsMenu
        actions={[baseAction, { key: 'delete', label: 'Delete', disabled: true, disabledReason: 'why', run: () => {} }]}
      />,
    );
    await open();
    const node = document.querySelector('[data-disabled-action="delete"]');
    expect(node).not.toBeNull();
    expect(node).toHaveAttribute('aria-disabled', 'true');
  });

  it('keeps a disabled action out of the actionable menu items', async () => {
    render(
      <RowActionsMenu
        actions={[
          baseAction,
          { key: 'edit', label: 'Edit details', run: () => {} },
          { key: 'delete', label: 'Delete', disabled: true, disabledReason: 'why', run: () => {} },
        ]}
      />,
    );
    await open();
    const items = screen.getAllByRole('menuitem').map((e) => e.textContent);
    expect(items).toContain('Open');
    expect(items).toContain('Edit details');
    // Present on screen, but not a selectable menu item.
    expect(items).not.toContain('Delete');
  });
});
