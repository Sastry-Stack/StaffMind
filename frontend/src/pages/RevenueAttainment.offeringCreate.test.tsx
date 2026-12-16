/**
 * Set GTM Target — a service offering created from inside the dialog must
 * appear in the dropdown you created it for.
 *
 * The whole point of the inline "+ New offering" is not leaving a half-filled
 * target form. If the list behind the <select> doesn't refresh, the user is
 * sent to Settings anyway and the affordance is worse than none — it looks
 * like the create silently failed.
 */
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const listMock = vi.fn();
const createMock = vi.fn();

vi.mock('@/lib/api/endpoints', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    ServiceOfferings: { list: () => listMock(), create: (b: unknown) => createMock(b) },
    Regions: { list: async () => [] },
    Users: { directory: async () => [] },
    Targets: { list: async () => [], create: async () => ({}) },
  };
});

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'u1', role: 'org_admin', region_id: 'r1' } }),
}));

import { SetTargetsDialog } from './RevenueAttainment';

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

const EXISTING = [{ id: 'o1', code: 'AI', name: 'AI/ML Solutions', is_active: true }];
const CREATED = { id: 'o2', code: 'TEST', name: 'Test Offering', is_active: true };

const renderDialog = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SetTargetsDialog fiscalYear={2026} />
    </QueryClientProvider>,
  );
};

describe('Set GTM Target — inline "+ New offering"', () => {
  it('shows the newly created offering in the Service offering dropdown', async () => {
    // First call = the dialog's initial load; every call after the create
    // returns the catalogue INCLUDING the new row, exactly as the API does
    // (verified live: create then list returns it immediately).
    listMock.mockImplementation(async () =>
      (createMock.mock.calls.length ? [...EXISTING, CREATED] : EXISTING));
    createMock.mockResolvedValue(CREATED);

    renderDialog();
    fireEvent.click(screen.getByRole('button', { name: /set targets/i }));

    await waitFor(() =>
      expect(screen.getByRole('option', { name: /AI\/ML Solutions/ })).toBeInTheDocument());
    expect(screen.queryByRole('option', { name: /Test Offering/ })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '+ New offering' }));

    fireEvent.change(await screen.findByPlaceholderText(/AI or INT-RPA/), {
      target: { value: 'TEST' },
    });
    fireEvent.change(screen.getByPlaceholderText(/AI & Automation/), {
      target: { value: 'Test Offering' },
    });
    fireEvent.click(screen.getByRole('button', { name: /create offering/i }));

    await waitFor(() => expect(createMock).toHaveBeenCalled());

    // The actual regression: the option must exist in the select the user was
    // filling in, without a page reload.
    await waitFor(() =>
      expect(screen.getByRole('option', { name: /Test Offering/ })).toBeInTheDocument());
  });

  it('selects the new offering, so the form is ready to save', async () => {
    listMock.mockImplementation(async () =>
      (createMock.mock.calls.length ? [...EXISTING, CREATED] : EXISTING));
    createMock.mockResolvedValue(CREATED);

    renderDialog();
    fireEvent.click(screen.getByRole('button', { name: /set targets/i }));
    await waitFor(() =>
      expect(screen.getByRole('option', { name: /AI\/ML Solutions/ })).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: '+ New offering' }));
    fireEvent.change(await screen.findByPlaceholderText(/AI or INT-RPA/), {
      target: { value: 'TEST' },
    });
    fireEvent.change(screen.getByPlaceholderText(/AI & Automation/), {
      target: { value: 'Test Offering' },
    });
    fireEvent.click(screen.getByRole('button', { name: /create offering/i }));

    await waitFor(() =>
      expect(screen.getByLabelText(/service offering/i)).toHaveValue('o2'));
  });
});
