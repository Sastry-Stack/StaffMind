/**
 * What an account option carries — and why the region is part of it.
 *
 * A lead (or an opportunity) belongs to the same region as its account. Asking
 * the user to re-state a region the account already knows invites a mismatch,
 * and a lead filed in a different region from its own account is not cosmetic:
 * Iron Rule 4 makes the two visible to different people, so the record reads as
 * having gone missing. The importer has always taken the same care in the
 * opposite direction — `_ensure_account` gives a new account the LEAD's region.
 *
 * `AccountResponse` has always returned `region_id`; only the picker's option
 * shape dropped it, which is why Opportunity Quick Create had to re-fetch the
 * whole account just to learn its region. Carrying it on the option removes
 * that round trip for every caller.
 *
 * Tested through the exported loader rather than the private mapper, matching
 * regionOptions.test.tsx.
 */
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
    // The hint is what the user reads in the dropdown; the id is what the form
    // acts on. Both come from the same row, so they cannot disagree.
    listAccounts.mockResolvedValueOnce([account()]);
    const [opt] = await loadAccounts();
    expect(opt.hint).toBe('United States');
  });

  it('reports NO region as null rather than an empty string', async () => {
    // The distinction matters to the caller: `opt.regionId || keep` must fall
    // through to the existing value. An empty string is falsy too, but null
    // says "this account has no region" rather than "the region is blank",
    // and Opportunity Quick Create surfaces exactly that as a refusal.
    listAccounts.mockResolvedValueOnce([account({ region_id: null, region_name: null })]);
    const [opt] = await loadAccounts();
    expect(opt.regionId).toBeNull();
    expect(opt.hint).toBeNull();
  });

  it('survives a row that omits the region keys entirely', async () => {
    // Older payloads and hand-built fixtures do this; the mapper must not
    // produce the string "undefined" for a region id.
    listAccounts.mockResolvedValueOnce([{ id: 'a-2', name: 'Foundry' }]);
    const [opt] = await loadAccounts();
    expect(opt.regionId).toBeNull();
    expect(opt.label).toBe('Foundry');
  });
});
