import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect } from 'vitest';

const SOURCE = readFileSync(join(__dirname, 'Leads.tsx'), 'utf-8');

function createModalAccountPicker(): string {
  const at = SOURCE.indexOf('value={newLead.accountId}');
  expect(at).toBeGreaterThan(-1);
  const start = SOURCE.lastIndexOf('<AccountPicker', at);
  const end = SOURCE.indexOf('/>', at);
  expect(start).toBeGreaterThan(-1);
  expect(end).toBeGreaterThan(start);
  return SOURCE.slice(start, end);
}

describe('lead creation — region follows the account', () => {
  it('sets the region from the selected account', () => {
    const block = createModalAccountPicker();
    expect(block).toContain('regionId:');
    expect(block).toContain('opt?.regionId');
  });

  it('never clears an existing region when the account has none', () => {
    const block = createModalAccountPicker();
    expect(block).toMatch(/regionId:\s*opt\?\.regionId\s*\|\|\s*p\.regionId/);
  });

  it('keeps clearing the primary contact, which does NOT survive the account', () => {
    const block = createModalAccountPicker();
    expect(block).toContain("primaryContactId: ''");
  });

  it('keeps the region picker label truthful without a second fetch', () => {
    const block = createModalAccountPicker();
    expect(block).toContain('setSelectedRegionLabel(opt.hint)');
  });

  it('leaves the region field editable rather than locking it', () => {
    expect(SOURCE).toMatch(/<RegionPicker[\s\S]{0,400}value=\{newLead\.regionId\}/);
    expect(SOURCE).toMatch(/value=\{newLead\.regionId\}[\s\S]{0,400}onChange=/);
  });
});


function inlineEditAccountPicker(): string {
  const at = SOURCE.indexOf("value={selected.accountId ?? ''}");
  expect(at).toBeGreaterThan(-1);
  const start = SOURCE.lastIndexOf('<AccountPicker', at);
  const end = SOURCE.indexOf('onAddNew=', at);
  return SOURCE.slice(start, end);
}

describe('lead edit — region follows the account', () => {
  it('sends the region in the SAME patch as the account', () => {
    const block = inlineEditAccountPicker();
    expect(block).toContain('account_id:');
    expect(block).toContain('region_id: opt.regionId');
    expect(block).toMatch(/patchLeadField\(\{[\s\S]*region_id/);
  });

  it('omits region entirely when the account has none', () => {
    const block = inlineEditAccountPicker();
    expect(block).toMatch(/\.\.\.\(opt\?\.regionId \? \{ region_id: opt\.regionId \} : \{\}\)/);
  });

  it('tells the user the region moved, and what that means', () => {
    const block = inlineEditAccountPicker();
    expect(block).toMatch(/const moved = [\s\S]*opt\.regionId !== \(selected\.regionId/);
    expect(block).toContain('toast.info');
    expect(block).toContain('who can see this lead');
  });

  it('only announces after the patch SUCCEEDED', () => {
    const block = inlineEditAccountPicker();
    expect(block).toMatch(/\.then\(\(ok\) => \{[\s\S]*if \(ok && moved\)/);
    expect(SOURCE).toContain('Promise<boolean>');
    expect(SOURCE).toMatch(/toast\.success\('Lead updated'\);[\s\S]{0,40}return true;/);
    expect(SOURCE).toMatch(/formatApiError\(err, 'Update failed'\)\);[\s\S]{0,40}return false;/);
  });

  it('still clears the primary contact on the edit surface too', () => {
    const block = inlineEditAccountPicker();
    expect(block).toContain('primary_contact_id: null');
  });
});
