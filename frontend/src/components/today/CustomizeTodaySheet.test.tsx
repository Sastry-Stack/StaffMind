/**
 * CustomizeTodaySheet — the width control, and what it refuses to offer.
 *
 * The sheet is ONE component serving both Today boards (rule 12). It knows
 * nothing about either: the server sends the blocks and the widths each one
 * reads well at, and this renders what it is given. These tests are about the
 * two ways that contract can quietly break — offering a width the server did
 * not, and failing to send the chosen one back.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';

const saveLayout = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Today: { saveLayout: (w: unknown) => saveLayout(w) },
}));

import { CustomizeTodaySheet } from './CustomizeTodaySheet';

type Span = 'third' | 'two_thirds' | 'full';
const widget = (key: string, spans: Span[], span: Span, visible = true) => ({
  key, title: key.replace(/_/g, ' '), description: `${key} description`, visible, span, spans,
});

const open = (widgets: ReturnType<typeof widget>[]) =>
  render(
    <CustomizeTodaySheet open onOpenChange={() => {}} widgets={widgets} onSaved={() => {}} />,
  );

/** The row for one block, so a query cannot drift onto a neighbour's buttons. */
const rowFor = (title: string) => screen.getByText(title).closest('li') as HTMLElement;

beforeEach(() => {
  saveLayout.mockReset();
  saveLayout.mockResolvedValue({ widgets: [], catalog: [] });
});

describe('width control', () => {
  it('offers exactly the widths the server named, and no others', () => {
    open([widget('positions_donut', ['third', 'two_thirds'], 'third')]);
    const row = rowFor('positions donut');
    expect(within(row).getByRole('button', { name: 'Narrow' })).toBeTruthy();
    expect(within(row).getByRole('button', { name: 'Wide' })).toBeTruthy();
    // `full` was NOT offered for this block — the donut has nothing to fill a
    // full row with — and the sheet must not invent it.
    expect(within(row).queryByRole('button', { name: 'Full' })).toBeNull();
  });

  it('renders no control at all for a block that cannot be resized', () => {
    // A Services rail widget: one column, one width. A chooser with a single
    // choice is a control that cannot do anything, so there isn't one.
    open([widget('my_tasks', ['full'], 'full')]);
    const row = rowFor('my tasks');
    expect(within(row).queryByRole('group')).toBeNull();
    expect(within(row).queryByRole('button', { name: 'Full' })).toBeNull();
  });

  it('survives a block that arrives with no spans at all', () => {
    // An older server, or a catalog entry mid-deploy. Rendering `undefined`
    // as a width list is a crash on a screen whose whole job is recovering
    // from a layout you dislike.
    const bare = { key: 'x', title: 'bare block', description: 'd', visible: true } as never;
    expect(() => open([bare])).not.toThrow();
    expect(screen.getByText('bare block')).toBeTruthy();
  });

  it('marks the current width as pressed, so the board and the sheet agree', () => {
    open([widget('requirements_by_type', ['third', 'two_thirds', 'full'], 'two_thirds')]);
    const row = rowFor('requirements by type');
    expect(within(row).getByRole('button', { name: 'Wide' }).getAttribute('aria-pressed')).toBe('true');
    expect(within(row).getByRole('button', { name: 'Narrow' }).getAttribute('aria-pressed')).toBe('false');
  });

  it('sends the chosen width on save', async () => {
    open([widget('requirements_by_type', ['third', 'two_thirds', 'full'], 'third')]);
    fireEvent.click(within(rowFor('requirements by type')).getByRole('button', { name: 'Full' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(saveLayout).toHaveBeenCalled());
    expect(saveLayout.mock.calls[0][0]).toEqual([
      { key: 'requirements_by_type', visible: true, span: 'full' },
    ]);
  });

  it('keeps a hidden block’s width', async () => {
    // Hiding is not forgetting: the width is what the block comes back at,
    // and clearing it would lose the arrangement every time somebody tried
    // the board without a section.
    open([widget('positions_donut', ['third', 'two_thirds'], 'two_thirds', false)]);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(saveLayout).toHaveBeenCalled());
    expect(saveLayout.mock.calls[0][0]).toEqual([
      { key: 'positions_donut', visible: false, span: 'two_thirds' },
    ]);
  });

  it('says so when the save fails, instead of looking saved', async () => {
    saveLayout.mockRejectedValue(new Error('nope'));
    open([widget('my_tasks', ['full'], 'full')]);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toBeTruthy();
  });
});
