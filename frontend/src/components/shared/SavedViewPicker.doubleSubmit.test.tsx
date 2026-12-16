/**
 * Saving a view twice in one keystroke burst.
 *
 * REPORTED 2026-11-18: "backend timeout and then it got saved". The server log
 * showed THREE POSTs 32ms apart — keyboard auto-repeat — one of which came back
 * a 500 from the unique index.
 *
 * `disabled={saving}` was already there and could not help: setState is async,
 * so the second keydown re-enters the handler before React has re-rendered the
 * disabled button. And Enter on the name field calls the handler directly,
 * bypassing the button entirely.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/lib/api/endpoints', () => ({
  SavedViews: {
    list: vi.fn(), save: vi.fn(), update: vi.fn(), remove: vi.fn(),
    shares: vi.fn(), setShares: vi.fn(), shareCount: vi.fn(),
    setMyDefault: vi.fn(), hide: vi.fn(), duplicate: vi.fn(),
  },
  ShareTargets: { search: vi.fn() },
}));

import { SavedViewPicker } from './SavedViewPicker';
import { SavedViews, type SavedViewPayload } from '@/lib/api/endpoints';

const api = SavedViews as unknown as Record<string, ReturnType<typeof vi.fn>>;
const payload = (): SavedViewPayload => ({
  q: '', sort: 'created_at', order: 'desc', date_preset: 'any',
  date_from: null, date_to: null, facets: {}, attention_active: false,
  hidden_columns: [], column_order: [],
});

beforeEach(() => {
  vi.clearAllMocks();
  api.list.mockResolvedValue({ items: [] });
  // Never resolves within the test: the window in which a second submit could
  // slip through is exactly while the first is in flight.
  api.save.mockReturnValue(new Promise(() => {}));
});

describe('SavedViewPicker — the save dialog cannot double-submit', () => {
  it('sends ONE request however many times Enter repeats', async () => {
    render(
      <SavedViewPicker
        entity="opportunities" noun="opportunities"
        currentPayload={payload} onApply={vi.fn()} onClear={vi.fn()}
      />,
    );
    fireEvent.keyDown(screen.getByTestId('saved-view-trigger'), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitem', { name: /Save as new view/i }));

    const input = await screen.findByTestId('saved-view-name');
    fireEvent.change(input, { target: { value: 'My view' } });

    // Auto-repeat: three keydowns in the same tick, which is what put three
    // POSTs on the wire.
    fireEvent.keyDown(input, { key: 'Enter' });
    fireEvent.keyDown(input, { key: 'Enter' });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(api.save).toHaveBeenCalled());
    expect(api.save).toHaveBeenCalledTimes(1);
  }, 30_000);
});
