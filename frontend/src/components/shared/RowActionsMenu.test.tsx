import { beforeAll, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { RowActionsMenu, type RowAction } from './RowActionsMenu';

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
    expect(screen.getByText('Delete')).toBeInTheDocument();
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
    expect(items).not.toContain('Delete');
  });
});
