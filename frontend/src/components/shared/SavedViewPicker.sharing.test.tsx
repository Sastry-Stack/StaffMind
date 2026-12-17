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
  q: '', sort: 'created_at', order: 'desc',
  date_preset: 'any', date_from: null, date_to: null,
  facets: {}, attention_active: false,
  hidden_columns: [], column_order: [],
});

const MINE = {
  id: 'v1', entity: 'opportunities', name: 'My pipeline', payload: payload(),
  is_default: false, is_mine: true, visibility: 'private',
  owner_name: null, created_at: null, updated_at: null,
};
const THEIRS = {
  id: 'v2', entity: 'opportunities', name: 'Q3 Commit', payload: payload(),
  is_default: false, is_mine: false, visibility: 'users',
  owner_name: 'Priya Raman', created_at: null, updated_at: null,
};

const openMenu = async () => {
  fireEvent.keyDown(screen.getByTestId('saved-view-trigger'), { key: 'Enter' });
  await screen.findByRole('menuitem', { name: /All opportunities/ });
};

const draw = () =>
  render(
    <SavedViewPicker
      entity="opportunities"
      noun="opportunities"
      currentPayload={() => payload()}
      onApply={vi.fn()}
      onClear={vi.fn()}
    />,
  );

const selectThenReopen = async (name: RegExp) => {
  await openMenu();
  fireEvent.click(screen.getByRole('menuitem', { name }));
  await waitFor(() =>
    expect(screen.getByTestId('saved-view-trigger')).toHaveTextContent(name),
  );
  fireEvent.keyDown(screen.getByTestId('saved-view-trigger'), { key: 'Enter' });
};

beforeEach(() => {
  vi.clearAllMocks();
  api.list.mockResolvedValue({ items: [MINE, THEIRS] });
  api.setMyDefault.mockResolvedValue({ ok: true });
  api.hide.mockResolvedValue({ ok: true });
  api.duplicate.mockResolvedValue({ ...MINE, id: 'v3', name: 'Q3 Commit (copy)' });
  api.shareCount.mockResolvedValue({ count: 0 });
});

describe('SavedViewPicker — shared views', () => {
  it('separates mine from shared, and names the owner', async () => {
    draw();
    await openMenu();

    expect(screen.getByText('My views')).toBeInTheDocument();
    expect(screen.getByText('Shared with me')).toBeInTheDocument();
    expect(screen.getByText(/shared by Priya Raman/i)).toBeInTheDocument();
  }, 30_000);

  it('offers a shared view no way to rename, re-save or delete it', async () => {
    draw();
    await selectThenReopen(/Q3 Commit/);

    expect(await screen.findByRole('menuitem', { name: /Duplicate to my views/i }))
      .toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /Remove from my list/i }))
      .toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /Rename/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /Save changes/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /Delete view/i })).not.toBeInTheDocument();
  }, 30_000);

  it('writes MY default to my own preference, not the owner’s row', async () => {
    draw();
    await selectThenReopen(/Q3 Commit/);
    fireEvent.click(await screen.findByRole('menuitem', { name: /Set as my default/i }));

    await waitFor(() => expect(api.setMyDefault).toHaveBeenCalledWith('v2', true));
    expect(api.update).not.toHaveBeenCalled();
  }, 30_000);

  it('keeps the owner menu intact on my own view, and adds Share', async () => {
    draw();
    await selectThenReopen(/My pipeline/);

    expect(await screen.findByRole('menuitem', { name: /^Share…$/ })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /Rename/i })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /Delete view/i })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /Duplicate to my views/i }))
      .not.toBeInTheDocument();
  }, 30_000);

  it('warns how far a shared view reaches before deleting it', async () => {
    api.list.mockResolvedValue({ items: [{ ...MINE, visibility: 'users' }] });
    api.shareCount.mockResolvedValue({ count: 4 });

    draw();
    await selectThenReopen(/My pipeline/);
    fireEvent.click(await screen.findByRole('menuitem', { name: /Delete view/i }));

    await waitFor(() => expect(api.shareCount).toHaveBeenCalledWith('v1'));
    expect(await screen.findByText(/Shared with 4 people/i)).toBeInTheDocument();
  }, 30_000);
});
