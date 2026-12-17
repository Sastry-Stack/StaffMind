import { describe, expect, it } from 'vitest';

import {
  ADMIN_ROLES,
  CATALOG_CREATE_ROLES,
  REGION_SCOPED_ROLES,
  CONTACT_WRITE_ROLES,
  LEAD_WRITE_ROLES,
  MANAGER_PLUS_ROLES,
  PIPELINE_WRITE_ROLES,
  canAddCatalogEntry,
  canAddRegion,
  canApproveMqlAtCreate,
  canApproveSqlAtCreate,
  canWriteContacts,
  canWriteLeads,
  canWritePipeline,
  isAdmin,
  isManagerPlus,
  isRegionLocked,
} from './roles';

const BACKEND = {
  PIPELINE_WRITE_ROLES: [
    'sales_rep', 'sales_ops', 'sales_manager', 'exec',
    'org_admin', 'super_admin', 'restricted_partner',
    'staffing_head', 'account_manager', 'recruiter',
  ],
  LEAD_WRITE_ROLES: [
    'sales_rep', 'sales_ops', 'sales_manager', 'exec',
    'org_admin', 'super_admin', 'restricted_partner',
    'staffing_head', 'account_manager', 'recruiter',
    'marketing_lead', 'delivery_pmo_system',
  ],
  CONTACT_WRITE_ROLES: [
    'sales_rep', 'sales_ops', 'sales_manager', 'exec',
    'org_admin', 'super_admin', 'restricted_partner',
    'staffing_head', 'account_manager', 'recruiter',
    'marketing_lead', 'pre_sales',
  ],
  DELETE_ROLES: ['sales_manager', 'exec', 'org_admin', 'super_admin', 'staffing_head'],
  PURGE_ROLES: ['org_admin', 'super_admin'],
  CATALOG_CREATE_ROLES: [
    'sales_rep', 'sales_ops', 'sales_manager', 'marketing_lead',
    'exec', 'org_admin', 'super_admin',
  ],
  REGION_SCOPED_ROLES: ['pre_sales', 'restricted_partner'],
  REGION_CREATE_ROLES: [
    'sales_rep', 'sales_ops', 'sales_manager', 'marketing_lead',
    'exec', 'org_admin', 'super_admin',
  ],
};

const same = (a: readonly string[], b: readonly string[]) =>
  expect([...a].sort()).toEqual([...b].sort());

describe('roles.ts mirrors the backend gates', () => {
  it('pipeline / contact write sets match', () => {
    same(PIPELINE_WRITE_ROLES, BACKEND.PIPELINE_WRITE_ROLES);
    same(CONTACT_WRITE_ROLES, BACKEND.CONTACT_WRITE_ROLES);
  });

  it('manager-plus mirrors DELETE_ROLES and admin mirrors PURGE_ROLES', () => {
    same(MANAGER_PLUS_ROLES, BACKEND.DELETE_ROLES);
    same(ADMIN_ROLES, BACKEND.PURGE_ROLES);
  });

  it('catalogue-add mirrors CATALOG_CREATE_ROLES', () => {
    same(CATALOG_CREATE_ROLES, BACKEND.CATALOG_CREATE_ROLES);
  });

  it('the lead write set differs from the backend ONLY by the system actor', () => {
    const missing = BACKEND.LEAD_WRITE_ROLES.filter(
      (r) => !(LEAD_WRITE_ROLES as readonly string[]).includes(r),
    );
    expect(missing).toEqual(['delivery_pmo_system']);
  });
});

describe('catalogue add — the 2026-08-12 widening', () => {
  it.each(['sales_rep', 'sales_manager', 'exec', 'marketing_lead', 'sales_ops',
    'org_admin', 'super_admin'])('%s may add a catalogue entry', (role) => {
    expect(canAddCatalogEntry(role)).toBe(true);
  });

  it('an external partner may NOT extend the org catalogue', () => {
    expect(canWritePipeline('restricted_partner')).toBe(true);
    expect(canAddCatalogEntry('restricted_partner')).toBe(false);
  });

  it.each(['delivery_pmo_system', 'delivery_pmo_user', 'pre_sales'])(
    '%s may not add a catalogue entry', (role) => {
      expect(canAddCatalogEntry(role)).toBe(false);
    });

  it('adding is NOT the same permission as renaming or removing', () => {
    expect(canAddCatalogEntry('sales_rep')).toBe(true);
    expect(isAdmin('sales_rep')).toBe(false);
    expect(isManagerPlus('sales_rep')).toBe(false);
  });
});

describe('no helper accepts a missing role', () => {
  it.each([canWritePipeline, canWriteLeads, canWriteContacts, canAddCatalogEntry,
    isAdmin, isManagerPlus])('rejects undefined / null / empty', (fn) => {
    expect(fn(undefined)).toBe(false);
    expect(fn(null)).toBe(false);
    expect(fn('')).toBe(false);
  });
});

describe('region add — narrower than the catalogue, because of Iron Rule 4', () => {
  it('region-scoped set mirrors the backend', () => {
    same(REGION_SCOPED_ROLES, BACKEND.REGION_SCOPED_ROLES);
  });

  it('canAddRegion resolves to exactly the backend REGION_CREATE_ROLES', () => {
    const all = [...new Set([...BACKEND.CATALOG_CREATE_ROLES, ...BACKEND.REGION_SCOPED_ROLES])];
    same(all.filter((r) => canAddRegion(r)), BACKEND.REGION_CREATE_ROLES);
  });

  it.each(['sales_rep', 'sales_manager'])(
    '%s is cross-region and may add one', (role) => {
      expect(canAddCatalogEntry(role)).toBe(true);
      expect(isRegionLocked(role)).toBe(false);
      expect(canAddRegion(role)).toBe(true);
    });

  it.each(['exec', 'sales_ops', 'marketing_lead', 'org_admin', 'super_admin'])(
    '%s may add a region', (role) => {
      expect(isRegionLocked(role)).toBe(false);
      expect(canAddRegion(role)).toBe(true);
    });

  it('pre_sales and restricted_partner are region-locked and cannot add', () => {
    for (const role of ['pre_sales', 'restricted_partner']) {
      expect(isRegionLocked(role)).toBe(true);
      expect(canAddRegion(role)).toBe(false);
    }
  });

  it('no role can add a region without being able to add a catalogue entry', () => {
    for (const role of [...BACKEND.CATALOG_CREATE_ROLES, ...BACKEND.REGION_SCOPED_ROLES,
      'delivery_pmo_user', 'pre_sales']) {
      if (canAddRegion(role)) expect(canAddCatalogEntry(role)).toBe(true);
    }
  });
});

describe('lead qualification at create — role decides which gate is offered', () => {
  it('Marketing gets MQL, never SQL', () => {
    expect(canApproveMqlAtCreate('marketing_lead')).toBe(true);
    expect(canApproveSqlAtCreate('marketing_lead')).toBe(false);
  });

  it('Sales roles get SQL', () => {
    for (const r of ['sales_rep', 'sales_ops', 'sales_manager']) {
      expect(canApproveSqlAtCreate(r)).toBe(true);
    }
  });

  it('a Sales Manager can decide BOTH gates', () => {
    expect(canApproveMqlAtCreate('sales_manager')).toBe(true);
    expect(canApproveSqlAtCreate('sales_manager')).toBe(true);
  });

  it.each(['pre_sales', 'delivery_pmo_user', 'restricted_partner'])(
    '%s is offered NO qualification option', (role) => {
      expect(canApproveMqlAtCreate(role)).toBe(false);
      expect(canApproveSqlAtCreate(role)).toBe(false);
    });

  it('mirrors the backend role sets exactly', () => {
    const BACKEND_MQL = ['marketing_lead', 'sales_manager', 'exec', 'org_admin', 'super_admin'];
    const BACKEND_SQL = ['sales_rep', 'sales_ops', 'sales_manager', 'exec', 'org_admin', 'super_admin'];
    const ALL = [...new Set([...BACKEND_MQL, ...BACKEND_SQL, 'pre_sales',
      'delivery_pmo_user', 'restricted_partner', 'delivery_pmo_system'])];
    same(ALL.filter((r) => canApproveMqlAtCreate(r)), BACKEND_MQL);
    same(ALL.filter((r) => canApproveSqlAtCreate(r)), BACKEND_SQL);
  });

  it('rejects a missing role', () => {
    for (const fn of [canApproveMqlAtCreate, canApproveSqlAtCreate]) {
      expect(fn(undefined)).toBe(false);
      expect(fn(null)).toBe(false);
      expect(fn('')).toBe(false);
    }
  });
});
