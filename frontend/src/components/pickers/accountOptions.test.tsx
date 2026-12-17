import { describe, expect, it, vi } from 'vitest';

const listAccounts = vi.fn();

vi.mock('@/lib/api/endpoints', () => ({
  Accounts: { list: (...a: unknown[]) => listAccounts(...a) },
  Regions: { list: vi.fn(), create: vi.fn() },
  Contacts: { list: vi.fn() },
  Leads: { list: vi.fn() },
  Opportunities: { list: vi.fn() },
  Offerings: { list: vi.fn() },
  Users: { directory: vi.fn() },
  LeadSources: { list: vi.fn() },
}));

vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: null }) }));

const { loadAccounts } = await import('./index');

const account = (over: Record<string, unknown> = {}) => ({
  id: 'a-1',
  name: 'Ridgeline Manufacturing',
  region_id: 'r-us',
  region_name: 'United States',
  ...over,
});

describe('account picker options', () => {
  it('carries the account’s region so a caller can default a region field', async () => {
    listAccounts.mockResolvedValueOnce([account()]);
    const [opt] = await loadAccounts();
    expect(opt.id).toBe('a-1');
    expect(opt.label).toBe('Ridgeline Manufacturing');
    expect(opt.regionId).toBe('r-us');
  });

  it('still shows the region NAME as the row hint', async () => {
    listAccounts.mockResolvedValueOnce([account()]);
    const [opt] = await loadAccounts();
    expect(opt.hint).toBe('United States');
  });

  it('reports NO region as null rather than an empty string', async () => {
    listAccounts.mockResolvedValueOnce([account({ region_id: null, region_name: null })]);
    const [opt] = await loadAccounts();
    expect(opt.regionId).toBeNull();
    expect(opt.hint).toBeNull();
  });

  it('survives a row that omits the region keys entirely', async () => {
    listAccounts.mockResolvedValueOnce([{ id: 'a-2', name: 'Foundry' }]);
    const [opt] = await loadAccounts();
    expect(opt.regionId).toBeNull();
    expect(opt.label).toBe('Foundry');
  });
});
