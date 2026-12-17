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

    fill(/^Code/, 'EU');
    expect(code).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryByRole('alert')).toBeNull();
  }, 15_000);

  it('cannot be submitted until a currency is chosen', async () => {
    api.create.mockResolvedValue({ id: 'r1' });
    open();
    fill(/^Name/, 'Europe');
    fill(/^Code/, 'EU');

    const create = screen.getByRole('button', { name: /Create region/ });
    expect(create).toBeDisabled();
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
