/**
 * SavedViewPicker — the behaviour a saved view is worth nothing without.
 *
 * Three properties carry the feature, and each is easy to ship broken:
 *
 *  - The MODIFIED marker. Without it a user cannot tell "my saved view" from
 *    "my saved view plus changes I have not kept", which makes Save meaningless.
 *  - A DEFAULT view auto-applies on a clean arrival but NOT behind a
 *    drill-through link. Getting that backwards silently hijacks every link from
 *    Today and the dashboards.
 *  - A view that fails to load leaves the grid working. The picker is a
 *    convenience; it must never take the list down with it.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/lib/api/endpoints', () => ({
  SavedViews: {
    list: vi.fn(), save: vi.fn(), update: vi.fn(), remove: vi.fn(),
  },
}));

import { SavedViewPicker } from './SavedViewPicker';
import { SavedViews, type SavedViewPayload } from '@/lib/api/endpoints';
import { toast } from 'sonner';

const api = SavedViews as unknown as Record<string, ReturnType<typeof vi.fn>>;
const errorToast = (toast as unknown as { error: ReturnType<typeof vi.fn> }).error;

const payload = (over: Partial<SavedViewPayload> = {}): SavedViewPayload => ({
  q: '', sort: 'created_at', order: 'desc',
  date_preset: 'any', date_from: null, date_to: null,
  facets: {}, attention_active: false,
  hidden_columns: [], column_order: [],
  ...over,
});

const view = (over: Record<string, unknown> = {}) => ({
  id: 'v1', entity: 'opportunities', name: 'My commit review',
  payload: payload({ q: 'acme' }), is_default: false,
  created_at: null, updated_at: null,
  ...over,
});

/** Radix DropdownMenu ignores a synthetic pointerdown in jsdom but opens on
 *  Enter — the same finding as TimeRangePicker.test.tsx. */
const openMenu = async () => {
  fireEvent.keyDown(screen.getByTestId('saved-view-trigger'), { key: 'Enter' });
  await screen.findByRole('menuitem', { name: /All opportunities/ });
};

const draw = (props: Record<string, unknown> = {}) => {
  const onApply = vi.fn();
  const onClear = vi.fn();
  render(
    <SavedViewPicker
      entity="opportunities"
      noun="opportunities"
      currentPayload={() => payload()}
      onApply={onApply}
      onClear={onClear}
      {...props}
    />,
  );
  return { onApply, onClear };
};

beforeEach(() => {
  vi.clearAllMocks();
  api.list.mockResolvedValue({ items: [] });
});

describe('SavedViewPicker — the resting state', () => {
  it('reads "All <noun>" when no view is applied', async () => {
    draw();
    await waitFor(() => expect(api.list).toHaveBeenCalledWith('opportunities'));
    expect(screen.getByTestId('saved-view-trigger')).toHaveTextContent('All opportunities');
  });

  it('says how to make one when there are none', async () => {
    draw();
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    await openMenu();
    expect(screen.getByText(/Filter the list, then save it here/)).toBeInTheDocument();
  });

  it('offers Save-as but not Save/Rename/Delete with nothing applied', async () => {
    draw();
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    await openMenu();
    expect(screen.getByRole('menuitem', { name: /Save as new view/ })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /^Save changes/ })).toBeNull();
    expect(screen.queryByRole('menuitem', { name: /Rename/ })).toBeNull();
    expect(screen.queryByRole('menuitem', { name: /Delete view/ })).toBeNull();
  });
});

describe('SavedViewPicker — applying a view', () => {
  it('pushes the saved payload into the grid', async () => {
    api.list.mockResolvedValue({ items: [view()] });
    const { onApply } = draw();
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    await openMenu();
    fireEvent.click(screen.getByRole('menuitem', { name: /My commit review/ }));
    expect(onApply).toHaveBeenCalledWith(expect.objectContaining({ q: 'acme' }));
  });

  it('"All <noun>" resets the grid rather than applying an empty view', async () => {
    api.list.mockResolvedValue({ items: [view()] });
    const { onClear, onApply } = draw();
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    await openMenu();
    fireEvent.click(screen.getByRole('menuitem', { name: /All opportunities/ }));
    expect(onClear).toHaveBeenCalled();
    expect(onApply).not.toHaveBeenCalled();
  });
});

describe('SavedViewPicker — the default view and deep links', () => {
  it('auto-applies the default on a clean arrival', async () => {
    api.list.mockResolvedValue({ items: [view({ is_default: true })] });
    const { onApply } = draw();
    await waitFor(() =>
      expect(onApply).toHaveBeenCalledWith(expect.objectContaining({ q: 'acme' })));
    expect(screen.getByTestId('saved-view-trigger')).toHaveTextContent('My commit review');
  });

  it('does NOT auto-apply behind a drill-through link', async () => {
    // The link promised a specific set of rows. A preference set for another
    // purpose must not replace them.
    api.list.mockResolvedValue({ items: [view({ is_default: true })] });
    const { onApply } = draw({ deepLinked: true });
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    expect(onApply).not.toHaveBeenCalled();
    expect(screen.getByTestId('saved-view-trigger')).toHaveTextContent('All opportunities');
  });

  it('still LISTS the default so it can be chosen deliberately', async () => {
    api.list.mockResolvedValue({ items: [view({ is_default: true })] });
    draw({ deepLinked: true });
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    await openMenu();
    expect(screen.getByRole('menuitem', { name: /My commit review/ })).toBeInTheDocument();
  });
});

describe('SavedViewPicker — the modified marker', () => {
  it('appears when live state diverges from the applied view', async () => {
    api.list.mockResolvedValue({ items: [view({ is_default: true })] });
    // The view holds q:'acme'; the grid reports q:'' — diverged.
    render(
      <SavedViewPicker
        entity="opportunities" noun="opportunities"
        currentPayload={() => payload({ q: '' })}
        onApply={vi.fn()} onClear={vi.fn()}
      />,
    );
    await waitFor(() =>
      expect(screen.getByTestId('saved-view-modified')).toBeInTheDocument());
  });

  it('is absent while the grid matches the view', async () => {
    api.list.mockResolvedValue({ items: [view({ is_default: true })] });
    render(
      <SavedViewPicker
        entity="opportunities" noun="opportunities"
        currentPayload={() => payload({ q: 'acme' })}
        onApply={vi.fn()} onClear={vi.fn()}
      />,
    );
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    expect(screen.queryByTestId('saved-view-modified')).toBeNull();
  });

  it('ignores hidden-column ORDER, which carries no meaning', async () => {
    // Hidden columns are a set. Re-hiding the same two in a different order is
    // not a change, and reporting it as one would leave the marker permanently
    // on for no reason.
    api.list.mockResolvedValue({
      items: [view({ is_default: true, payload: payload({ hidden_columns: ['a', 'b'] }) })],
    });
    render(
      <SavedViewPicker
        entity="opportunities" noun="opportunities"
        currentPayload={() => payload({ hidden_columns: ['b', 'a'] })}
        onApply={vi.fn()} onClear={vi.fn()}
      />,
    );
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    expect(screen.queryByTestId('saved-view-modified')).toBeNull();
  });

  it('DOES notice a change in column order, which does carry meaning', async () => {
    api.list.mockResolvedValue({
      items: [view({ is_default: true, payload: payload({ column_order: ['a', 'b'] }) })],
    });
    render(
      <SavedViewPicker
        entity="opportunities" noun="opportunities"
        currentPayload={() => payload({ column_order: ['b', 'a'] })}
        onApply={vi.fn()} onClear={vi.fn()}
      />,
    );
    await waitFor(() =>
      expect(screen.getByTestId('saved-view-modified')).toBeInTheDocument());
  });
});

describe('SavedViewPicker — saving', () => {
  it('refuses a blank name ON the field, and the button stays clickable', async () => {
    draw();
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    await openMenu();
    fireEvent.click(screen.getByRole('menuitem', { name: /Save as new view/ }));

    const save = await screen.findByTestId('saved-view-save');
    // Rule 12: never disabled for an empty required field, or the refusal below
    // could never fire.
    expect(save).not.toBeDisabled();
    fireEvent.click(save);

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/name/i));
    expect(api.save).not.toHaveBeenCalled();
  });

  it('saves the grid state under the typed name', async () => {
    api.save.mockResolvedValue(view({ id: 'new', name: 'Q3 push' }));
    render(
      <SavedViewPicker
        entity="opportunities" noun="opportunities"
        currentPayload={() => payload({ q: 'push', facets: { stage: 'closing' } })}
        onApply={vi.fn()} onClear={vi.fn()}
      />,
    );
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    await openMenu();
    fireEvent.click(screen.getByRole('menuitem', { name: /Save as new view/ }));

    const box = await screen.findByPlaceholderText(/commit review/i);
    fireEvent.change(box, { target: { value: '  Q3 push  ' } });
    fireEvent.click(screen.getByTestId('saved-view-save'));

    await waitFor(() => expect(api.save).toHaveBeenCalledWith({
      entity: 'opportunities',
      name: 'Q3 push',   // trimmed
      payload: expect.objectContaining({ q: 'push', facets: { stage: 'closing' } }),
    }));
  });
});

describe('SavedViewPicker — failure never takes the grid with it', () => {
  it('renders the resting state when the list call fails', async () => {
    api.list.mockRejectedValue(new Error('offline'));
    const { onApply, onClear } = draw();
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    // No crash, no toast shouting at the user about a convenience feature, and
    // crucially no state pushed into the grid.
    expect(screen.getByTestId('saved-view-trigger')).toHaveTextContent('All opportunities');
    expect(onApply).not.toHaveBeenCalled();
    expect(onClear).not.toHaveBeenCalled();
    expect(errorToast).not.toHaveBeenCalled();
  });
});
