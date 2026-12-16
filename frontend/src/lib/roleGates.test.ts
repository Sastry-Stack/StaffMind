/**
 * The sidebar and the router must agree about who may open what.
 *
 * They used to keep separate copies of ROLE_GATES, with a comment in App.tsx
 * telling the next person to hand-mirror it into AppLayout.tsx. Three entries
 * drifted, and the failure was silent in both directions:
 *
 *   * a route gated but MISSING from the sidebar's copy rendered a link for
 *     every role, because an unlisted path reads as allowed -> click ->
 *     redirected to /today. A Sales Manager hit this on Email Integration.
 *   * `/settings/deleted-records` was in the sidebar's copy only, so
 *     App.tsx's `ROLE_GATES['/settings/deleted-records']` was `undefined` and
 *     the recycle-bin route rendered with NO gate at all.
 *
 * One shared object makes disagreement impossible. These tests guard what a
 * shared object cannot: that every gate a ROUTE asks for actually EXISTS, and
 * that every sidebar entry pointing at a gated path is filtered by it.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';

import { IMPORT_ROLES, ROLE_GATES } from './roleGates';

const read = (rel: string) => readFileSync(join(__dirname, '..', rel), 'utf8');

describe('role gates', () => {
  it('is the only definition — no file keeps a second copy', () => {
    for (const f of ['App.tsx', 'components/layout/AppLayout.tsx']) {
      const src = read(f);
      expect(src, `${f} declares its own ROLE_GATES`).not.toMatch(
        /const ROLE_GATES\s*(:|=)/,
      );
      expect(src, `${f} should import the shared map`).toMatch(
        /from '@\/lib\/roleGates'/,
      );
    }
  });

  it('every gate a route asks for exists in the map', () => {
    // `roles={ROLE_GATES['/x']}` with no '/x' key yields undefined, and
    // ProtectedRoute treats undefined as "no gate" — an ungated admin route
    // that LOOKS gated at the call site. This is how deleted-records slipped.
    const src = read('App.tsx');
    const asked = [...src.matchAll(/ROLE_GATES\['([^']+)'\]/g)].map((m) => m[1]);
    expect(asked.length).toBeGreaterThan(10);
    const missing = asked.filter((p) => !(p in ROLE_GATES));
    expect(missing, `routes referencing absent gates: ${missing.join(', ')}`)
      .toEqual([]);
  });

  it('names only roles the backend UserRole enum defines', () => {
    // A typo'd or retired role silently locks everyone out of a page: the gate
    // simply never matches. `sales_leader` and `admin` are the retired aliases.
    const KNOWN = new Set([
      'sales_rep', 'sales_manager', 'sales_ops', 'pre_sales', 'marketing_lead',
      'exec', 'org_admin', 'super_admin', 'delivery_pmo_user',
      'delivery_pmo_system', 'restricted_partner',
      // The vendor's operator. Belongs to the `platform` organization, which
      // holds no business data, and administers TENANTS rather than records.
      // Deliberately NOT a tenant role: no tenant-side path can grant it.
      'platform_admin',
      // Talent Solutions (0098) — UserRole.STAFFING_HEAD / ACCOUNT_MANAGER /
      // RECRUITER. First gated by name for the Staffing benchmarks tab (0113).
      'staffing_head', 'account_manager', 'recruiter',
    ]);
    for (const [path, roles] of Object.entries(ROLE_GATES)) {
      expect(roles.length, `${path} has an empty gate — nobody could open it`)
        .toBeGreaterThan(0);
      for (const r of roles) {
        expect(KNOWN.has(r), `${path} names unknown role "${r}"`).toBe(true);
      }
    }
  });

  it('gates the settings sub-paths the sidebar offers', () => {
    // Each sidebar child under Settings that has a gate must be gated here, or
    // the entry shows for roles that cannot open it. Read from the nav source so
    // adding an entry without a gate fails the suite rather than the user.
    const nav = read('components/layout/AppLayout.tsx');
    const paths = [...nav.matchAll(/path: '(\/settings\/[a-z0-9-]+)'/g)].map((m) => m[1]);
    expect(paths.length).toBeGreaterThan(8);
    const ungated = paths.filter((p) => !(p in ROLE_GATES));
    expect(
      ungated,
      `settings entries with no gate — visible to every role: ${ungated.join(', ')}`,
    ).toEqual([]);
  });

  it('lets a sales_manager reach Sales Pairings but not Email Integration', () => {
    // The concrete case reported: both entries rendered, one worked.
    const can = (path: string, role: string) => ROLE_GATES[path]?.includes(role);
    expect(can('/settings/pairings', 'sales_manager')).toBe(true);
    expect(can('/settings/email-integration', 'sales_manager')).toBe(false);
    // And the gate exists at all, so the sidebar filter can act on it.
    expect(ROLE_GATES['/settings/email-integration']).toBeDefined();
  });
});

/**
 * Bulk Import needed THREE gates to agree, and they didn't.
 *
 * The nav item and the route were widened for the uploader (2026-08-20), but
 * Settings.tsx gated the TAB separately on its admin-tab set — so a Sales Rep
 * saw "Bulk Import" in the sidebar, clicked it, was let through the route, and
 * landed on a Settings page with the import panel absent. The sidebar promised
 * a page the page then declined to render: the same failure this file was
 * written to prevent, one layer deeper than it was looking.
 *
 * These tests hold the three to a single constant. A future widening (or
 * narrowing) then cannot be applied to two of the three.
 */
describe('bulk import — nav, route and tab share one gate', () => {
  it('the route gate IS the shared constant, not a copy of its contents', () => {
    // Identity, not equality: a copied array would satisfy toEqual and could
    // then drift by one entry, which is exactly how this broke.
    expect(ROLE_GATES['/settings/bulk-import']).toBe(IMPORT_ROLES);
  });

  it('Settings.tsx gates the tab on the shared constant', () => {
    const settings = read('pages/Settings.tsx');
    expect(settings).toContain("import { IMPORT_ROLES } from '@/lib/roleGates'");
    expect(settings).toMatch(/canBulkImport\s*=\s*!!user\s*&&\s*IMPORT_ROLES\.includes/);
    // And it must NOT be back on the admin-only set.
    expect(settings).not.toMatch(/canBulkImport\s*=\s*!!user\s*&&\s*ADMIN_TAB_ROLES/);
  });

  it('renders both the tab trigger and its content off that one flag', () => {
    // A trigger without content is a tab that opens onto nothing; content
    // without a trigger is a page you can only reach by typing the URL.
    const settings = read('pages/Settings.tsx');
    expect(settings).toContain('{canBulkImport && (');
    expect(
      (settings.match(/\{canBulkImport && \(/g) ?? []).length,
    ).toBeGreaterThanOrEqual(2);
  });

  it('includes the role that prompted the change, and still excludes machines', () => {
    expect(IMPORT_ROLES).toContain('sales_rep');
    // delivery_pmo_system never signs in — a UI gate for it would be noise.
    expect(IMPORT_ROLES).not.toContain('delivery_pmo_system');
  });

  it('a rep granted the page is a rep the sidebar will show it to', () => {
    // AppLayout filters nav items through ROLE_GATES, so this is the whole
    // chain: gate -> sidebar -> route -> tab.
    const nav = read('components/layout/AppLayout.tsx');
    expect(nav).toContain("path: '/settings/bulk-import'");
    expect(ROLE_GATES['/settings/bulk-import']).toContain('sales_rep');
  });
});
