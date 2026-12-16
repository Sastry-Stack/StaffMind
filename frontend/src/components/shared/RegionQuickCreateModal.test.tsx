/**
 * RegionQuickCreateModal — a migrated form's refusal, end to end.
 *
 * The shared useFieldGuard has its own unit tests; this one proves the wiring
 * is real in a form users actually hit: a bad region code must mark THAT input,
 * name the reason under it, and take focus — not just float a toast.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));
vi.mock('@/lib/api/endpoints', () => ({ Regions: { create: vi.fn() } }));

import { RegionQuickCreateModal } from './RegionQuickCreateModal';
import { Regions as RegionsApi } from '@/lib/api/endpoints';
import { REGION_CURRENCY_CODES } from '@/lib/currencies';
import { toast } from 'sonner';

const api = RegionsApi as unknown as Record<string, ReturnType<typeof vi.fn>>;
const errorToast = (toast as unknown as { error: ReturnType<typeof vi.fn> }).error;

const open = () =>
  render(<RegionQuickCreateModal open onClose={() => {}} onCreated={() => {}} />);

const fill = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

beforeEach(() => { api.create.mockReset(); errorToast.mockReset(); });

describe('RegionQuickCreateModal', () => {
  it('marks the code field when the code is malformed', async () => {
    open();
    fill(/^Name/, 'Europe');
    fill(/^Code/, '_BAD');
    fill(/Default currency/, 'EUR');
    fireEvent.click(screen.getByRole('button', { name: /Create region/ }));

    const code = screen.getByLabelText(/^Code/);
    await waitFor(() => expect(code).toHaveAttribute('aria-invalid', 'true'));
    expect(screen.getByRole('alert')).toHaveTextContent(/uppercase letters/i);
    expect(code).toHaveFocus();
    expect(errorToast).toHaveBeenCalledOnce();
    expect(api.create).not.toHaveBeenCalled();

    // Editing the field clears the mark without eating the form's own onChange.
    fill(/^Code/, 'EU');
    expect(code).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryByRole('alert')).toBeNull();
  }, 15_000);

  // Currency used to be a free-text box, and this test typed "EU" to trigger
  // the guard. It is now a <select> over the server's allow-list, so a wrong
  // code is UNREACHABLE rather than refused — the failure mode was designed
  // out. What still needs pinning is that the list can only produce codes the
  // API accepts, and that nothing can be submitted without one.
  it('cannot be submitted until a currency is chosen', async () => {
    api.create.mockResolvedValue({ id: 'r1' });
    open();
    fill(/^Name/, 'Europe');
    fill(/^Code/, 'EU');

    const create = screen.getByRole('button', { name: /Create region/ });
    expect(create).toBeDisabled();          // no currency picked yet
    fireEvent.click(create);
    expect(api.create).not.toHaveBeenCalled();

    fill(/Default currency/, 'EUR');
    expect(create).toBeEnabled();
    fireEvent.click(create);
    await waitFor(() => expect(api.create).toHaveBeenCalledOnce());
    expect(api.create.mock.calls[0][0]).toMatchObject({
      code: 'EU', name: 'Europe', default_currency: 'EUR',
    });
  }, 15_000);

  it('offers only currencies the API will accept', async () => {
    open();
    const cur = screen.getByLabelText(/Default currency/) as HTMLSelectElement;
    const codes = [...cur.options].map((o) => o.value).filter(Boolean);

    expect(codes.length).toBe(REGION_CURRENCY_CODES.length);
    expect(new Set(codes)).toEqual(new Set(REGION_CURRENCY_CODES));
    // The full ISO catalogue is ~156 codes; 126 of them 422 on this endpoint,
    // so their presence here would be a dead end for the admin.
    expect(codes).not.toContain('AFN');
    expect(codes).toContain('USD');
  }, 15_000);

  it('names each option so an admin picks a currency, not a code', () => {
    open();
    const cur = screen.getByLabelText(/Default currency/) as HTMLSelectElement;
    const usd = [...cur.options].find((o) => o.value === 'USD');
    expect(usd?.textContent).toBe('USD — US Dollar');
  }, 15_000);
});
