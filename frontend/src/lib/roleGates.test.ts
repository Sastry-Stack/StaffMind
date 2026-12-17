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
    const src = read('App.tsx');
    const asked = [...src.matchAll(/ROLE_GATES\['([^']+)'\]/g)].map((m) => m[1]);
    expect(asked.length).toBeGreaterThan(10);
    const missing = asked.filter((p) => !(p in ROLE_GATES));
    expect(missing, `routes referencing absent gates: ${missing.join(', ')}`)
      .toEqual([]);
  });

  it('names only roles the backend UserRole enum defines', () => {
    const KNOWN = new Set([
      'sales_rep', 'sales_manager', 'sales_ops', 'pre_sales', 'marketing_lead',
      'exec', 'org_admin', 'super_admin', 'delivery_pmo_user',
      'delivery_pmo_system', 'restricted_partner',
      'platform_admin',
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
    const can = (path: string, role: string) => ROLE_GATES[path]?.includes(role);
    expect(can('/settings/pairings', 'sales_manager')).toBe(true);
    expect(can('/settings/email-integration', 'sales_manager')).toBe(false);
    expect(ROLE_GATES['/settings/email-integration']).toBeDefined();
  });
});

describe('bulk import — nav, route and tab share one gate', () => {
  it('the route gate IS the shared constant, not a copy of its contents', () => {
    expect(ROLE_GATES['/settings/bulk-import']).toBe(IMPORT_ROLES);
  });

  it('Settings.tsx gates the tab on the shared constant', () => {
    const settings = read('pages/Settings.tsx');
    expect(settings).toContain("import { IMPORT_ROLES } from '@/lib/roleGates'");
    expect(settings).toMatch(/canBulkImport\s*=\s*!!user\s*&&\s*IMPORT_ROLES\.includes/);
    expect(settings).not.toMatch(/canBulkImport\s*=\s*!!user\s*&&\s*ADMIN_TAB_ROLES/);
  });

  it('renders both the tab trigger and its content off that one flag', () => {
    const settings = read('pages/Settings.tsx');
    expect(settings).toContain('{canBulkImport && (');
    expect(
      (settings.match(/\{canBulkImport && \(/g) ?? []).length,
    ).toBeGreaterThanOrEqual(2);
  });

  it('includes the role that prompted the change, and still excludes machines', () => {
    expect(IMPORT_ROLES).toContain('sales_rep');
    expect(IMPORT_ROLES).not.toContain('delivery_pmo_system');
  });

  it('a rep granted the page is a rep the sidebar will show it to', () => {
    const nav = read('components/layout/AppLayout.tsx');
    expect(nav).toContain("path: '/settings/bulk-import'");
    expect(ROLE_GATES['/settings/bulk-import']).toContain('sales_rep');
  });
});
