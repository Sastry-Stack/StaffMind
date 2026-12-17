import { describe, expect, it } from 'vitest';

import {
  PLATFORM_ADMIN_PATHS,
  ROLE_GATES,
  platformAdminCanAccess,
} from './roleGates';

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
    expect(platformAdminCanAccess('/settings/users')).toBe(false);
  });

  it('reaches nested paths under an allowed leaf', () => {
    expect(platformAdminCanAccess('/settings/platform/some-org')).toBe(true);
  });

  it('does NOT reach a sibling settings tab that merely starts alike', () => {
    expect(platformAdminCanAccess('/settings/lead-sources')).toBe(false);
    expect(platformAdminCanAccess('/settings/ai-models')).toBe(false);
  });
});

describe('the allow-list stays small', () => {
  it('lists only settings paths', () => {
    for (const p of PLATFORM_ADMIN_PATHS) {
      expect(p.startsWith('/settings')).toBe(true);
    }
  });

  it('is short enough to read in one glance', () => {
    expect(PLATFORM_ADMIN_PATHS.length).toBeLessThanOrEqual(5);
    expect(PLATFORM_ADMIN_PATHS).not.toContain('/settings');
  });
});

describe('no other role is affected', () => {
  it('platform_admin appears in no ROLE_GATES entry except its own', () => {
    const granting = Object.entries(ROLE_GATES)
      .filter(([, roles]) => roles.includes('platform_admin'))
      .map(([path]) => path);
    expect(granting.sort()).toEqual(['/settings/platform']);
  });

  it('ordinary roles still reach their destinations', () => {
    expect(ROLE_GATES['/mission-control']).toContain('sales_manager');
    expect(ROLE_GATES['/leads']).toBeUndefined();
  });
});
