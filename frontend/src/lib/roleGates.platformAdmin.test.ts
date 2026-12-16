/**
 * A platform operator's nav shows one thing.
 *
 * The bug this pins: `canAccess` treats a path ABSENT from `ROLE_GATES` as
 * open. That default is right for ordinary roles — genuinely ungated
 * destinations stay reachable — and exactly wrong for a platform operator,
 * who was shown Leads, Opportunities, Accounts, Contacts, Activities and Ask
 * StaffMind. Every one of those renders an EMPTY page, because their organization
 * holds no business data.
 *
 * That is worse than a permissions error. An empty Leads page and a broken
 * Leads page look identical, so the operator cannot tell "this isn't for you"
 * from "this is down", and neither can whoever they report it to.
 *
 * The fix inverts the rule for this one role: allow-list rather than gate.
 * These tests pin the inversion, and pin that it did not leak into any other
 * role — because the same mechanism, applied one role too widely, would hide
 * the product from the people who use it.
 */
import { describe, expect, it } from 'vitest';

import {
  PLATFORM_ADMIN_PATHS,
  ROLE_GATES,
  platformAdminCanAccess,
} from './roleGates';

/** Every business destination in the primary nav, by path. */
const BUSINESS_DESTINATIONS = [
  '/today',
  '/leads',
  '/opportunities',
  '/accounts',
  '/contacts',
  '/activities',
  '/approvals',
  '/revenue-attainment',
  '/forecasting',
  '/mission-control',
  '/agent-ops',
  '/audit-log',
];

describe('a platform operator sees no business destination', () => {
  it.each(BUSINESS_DESTINATIONS)('%s is not reachable', (path) => {
    expect(platformAdminCanAccess(path)).toBe(false);
  });

  it('reaches the platform control plane', () => {
    expect(platformAdminCanAccess('/settings/platform')).toBe(true);
  });

  it('does NOT reach user administration', () => {
    // That page administers the CALLER's own org — for an operator, the
    // platform org. It would look like the answer to "reset a customer's
    // locked-out admin" and would not be it. That belongs on the platform
    // API, where it can name which tenant it acts on.
    expect(platformAdminCanAccess('/settings/users')).toBe(false);
  });

  it('reaches nested paths under an allowed leaf', () => {
    expect(platformAdminCanAccess('/settings/platform/some-org')).toBe(true);
  });

  it('does NOT reach a sibling settings tab that merely starts alike', () => {
    // `startsWith` on a bare string would make '/settings/platform-secrets'
    // reachable from '/settings/platform'. The boundary is a path segment.
    expect(platformAdminCanAccess('/settings/lead-sources')).toBe(false);
    expect(platformAdminCanAccess('/settings/ai-models')).toBe(false);
  });
});

describe('the allow-list stays small', () => {
  it('lists only settings paths', () => {
    // If a business path is ever added here, the operator regains an empty
    // page and the boundary silently softens.
    for (const p of PLATFORM_ADMIN_PATHS) {
      expect(p.startsWith('/settings')).toBe(true);
    }
  });

  it('is short enough to read in one glance', () => {
    // Not arbitrary: the whole argument for an allow-list over ~40 gate
    // entries is that it is short enough to audit. If it grows past a handful,
    // that argument has stopped being true and the approach needs revisiting.
    expect(PLATFORM_ADMIN_PATHS.length).toBeLessThanOrEqual(5);
    // And each entry is a LEAF, not a section: a bare '/settings' matched
    // every tab beneath it by prefix, which is how the first version of this
    // list accidentally granted Lead Sources and AI Models.
    expect(PLATFORM_ADMIN_PATHS).not.toContain('/settings');
  });
});

describe('no other role is affected', () => {
  it('platform_admin appears in no ROLE_GATES entry except its own', () => {
    // The inversion must not be achieved by quietly adding platform_admin to
    // gates — that would grant it the destination rather than hiding it.
    const granting = Object.entries(ROLE_GATES)
      .filter(([, roles]) => roles.includes('platform_admin'))
      .map(([path]) => path);
    expect(granting.sort()).toEqual(['/settings/platform']);
  });

  it('ordinary roles still reach their destinations', () => {
    // The guard against over-applying the inversion: a rep's Leads, a
    // manager's Mission Control.
    expect(ROLE_GATES['/mission-control']).toContain('sales_manager');
    // Leads is ungated by design — absent from the map means open, which is
    // the default platform_admin now bypasses and everyone else still uses.
    expect(ROLE_GATES['/leads']).toBeUndefined();
  });
});
