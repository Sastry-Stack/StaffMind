/**
 * Which regions a form may OFFER.
 *
 * `GET /regions` returns every row, `is_active: false` included, and nothing
 * filtered it — so an admin who retired a region saw no effect anywhere, and
 * `delete_region`'s own advice ("or disable this region instead") was a no-op.
 * Four leftover test regions sat in every picker for that reason.
 *
 * The rules, and why each has to hold:
 *   - a disabled region is not offered for new records (that is what disabling
 *     means);
 *   - the region a record is ALREADY in stays listed, or editing that record
 *     shows an empty picker and a save can blank a field nobody touched;
 *   - the region-locked narrowing (a rep sees only their own region) still
 *     applies, and its empty-list fallback still applies.
 */
import { describe, expect, it, vi } from 'vitest';

const listRegions = vi.fn();

vi.mock('@/lib/api/endpoints', () => ({
  Regions: { list: (...a: unknown[]) => listRegions(...a), create: vi.fn() },
  Accounts: { list: vi.fn() },
  Contacts: { list: vi.fn() },
  Leads: { list: vi.fn() },
  Opportunities: { list: vi.fn() },
  Offerings: { list: vi.fn() },
  Users: { directory: vi.fn() },
  LeadSources: { list: vi.fn() },
}));

vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: null }) }));

const { loadRegionsFor } = await import('./index');

const region = (id: string, code: string, is_active = true) => ({
  id, code, name: `Region ${code}`, default_currency: 'USD', is_active,
});

const ACTIVE = region('r-us', 'US');
const DISABLED = region('r-tes', 'TES', false);

describe('loadRegionsFor', () => {
  it('offers active regions and drops disabled ones', async () => {
    listRegions.mockResolvedValueOnce([ACTIVE, DISABLED]);
    const opts = await loadRegionsFor('org_admin', null, null)();
    expect(opts.map((o) => o.id)).toEqual(['r-us']);
  });

  it('keeps a disabled region when it is the record’s current value', async () => {
    // Otherwise the picker renders blank on a record already filed there.
    listRegions.mockResolvedValueOnce([ACTIVE, DISABLED]);
    const opts = await loadRegionsFor('org_admin', null, 'r-tes')();
    expect(opts.map((o) => o.id).sort()).toEqual(['r-tes', 'r-us']);
  });

  it('does not resurrect a DIFFERENT disabled region', async () => {
    const other = region('r-old', 'OLD', false);
    listRegions.mockResolvedValueOnce([ACTIVE, DISABLED, other]);
    const opts = await loadRegionsFor('org_admin', null, 'r-tes')();
    expect(opts.map((o) => o.id)).not.toContain('r-old');
  });

  it('still narrows a region-locked role to its own region', async () => {
    const mine = region('r-mine', 'MINE');
    listRegions.mockResolvedValueOnce([ACTIVE, mine]);
    const opts = await loadRegionsFor('pre_sales', 'r-mine', null)();
    expect(opts.map((o) => o.id)).toEqual(['r-mine']);
  });

  it('shows NOTHING when a locked actor’s own region is gone', async () => {
    // This asserted the opposite until Phase 11a, on the reasoning that an
    // empty picker is a worse dead end than a refused submit. That held while
    // every region was visible to everyone.
    //
    // It does not now: `/regions` returns only the caller's org, so the exact
    // situation this branch fires on — "your region is not in the list" — is
    // the one where showing the full list hands a region-LOCKED user the whole
    // catalogue. Widening a lock because the lock could not be satisfied is
    // the wrong direction to fail.
    listRegions.mockResolvedValueOnce([ACTIVE]);
    const opts = await loadRegionsFor('pre_sales', 'r-vanished', null)();
    expect(opts).toEqual([]);
  });

  it('survives a response that is not an array', async () => {
    listRegions.mockResolvedValueOnce(null);
    expect(await loadRegionsFor('org_admin', null, null)()).toEqual([]);
  });
});
